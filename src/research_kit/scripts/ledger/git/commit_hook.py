"""git's commit-msg hook that ends the message of a commit by hand with the list of its
entries, as message.py describes it.

HOOK takes the entries from what was typed, else from an id in the first line of the
message, from the task branch t/T-n or from the messages of a squash, and the lasting
ids from the ledger's weekly files; without one the number stands alone. It
runs after the editor, needs sh and git only, never rk, and never stops a commit. rk
keeps the text in the repo's common git folder (one per clone, all worktrees use it);
the hook file git runs only calls it, so a newer kit renews the text and never a file of
the user.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal, NamedTuple

from research_kit.scripts.ledger import git, project

OURS: str = "# research-kit: adds the "  # in the hook of every rk
MARK: str = f"{OURS}list Ledger: (rk trail)"
# scripts/githooks/commit-msg of the kit's own repo is this text (test_commit_hook.py)
HOOK: str = f"#!/bin/sh\n{MARK}\n" + r"""# No way out of it stops a commit.
# What was typed stays byte for byte, but for the lines that name the entries.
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
# Each week rk begins a file that git does not know: `git commit -a` leaves it out, and a
# pull may ask to move it away. A word on stdout, which git shows (the line that calls this
# hook drops stderr), where git has the project's ledger; none for a file that git ignores.
# The index of git, not that of `git commit FILE`, which lacks what was added before.
set --
for pm in pm */pm */*/pm; do
  [ -f "$pm/ledger.jsonl" ] && [ -d "$pm/ledger" ] &&
    set -- "$@" ":(top,literal)$pm/ledger.jsonl" ":(top,literal)$pm/ledger"
done
[ $# = 0 ] || (
  unset GIT_INDEX_FILE
  git -c core.quotePath=false ls-files -t -co --exclude-standard -- "$@"
) | awk '
  { at = pm = substr($0, 3) }
  !/^[?]/ && sub("ledger[.]jsonl$", "ledger", pm) { known[pm] = 1 }
  /^[?]/ && sub("/[0-9]+/[0-9]+-W[0-9]+-ledger[.]jsonl$", "", pm) {
    if (!n[pm]++) new[pm] = at
  }
  END {
    for (pm in new) if (pm in known) {
      s = n[pm] > 1 ? " and " n[pm] - 1 " more are" : " is"
      print "rk: " new[pm] s " not in git, so this commit leaves " \
        (n[pm] > 1 ? "them" : "it") " out. Run: git add \":/" pm "\""
    }
  }'
# The lines of a message that name entries: the list, the same in one line, and Task: of
# older commits. sees() marks them in drop and, with say, prints what they name: T-5,
# T-5=<lasting id> or none. A list with any other line in it counts as text, all of it:
# nobody would notice that a part of it is missing.
sees='
  function bare(s) { sub(/[ \t\r]+$/, "", s); return s }
  function words(s,   w) {
    while (match(s, /""" + git.message.ITEM + r"""|none/)) {
      w = substr(s, RSTART, RLENGTH); s = substr(s, RSTART + RLENGTH)
      sub(/ *[(]/, "=", w); sub(/[)]/, "", w); print w
    }
  }
  function sees(line, n, drop, say,   i, j) {
    for (i = 1; i <= n; i++) {
      j = i
      if (bare(line[i]) == "Ledger:") {
        while (j < n && bare(line[j + 1]) ~ /^""" + git.message.LISTED + r"""$/) j++
        if (j == i || j < n && bare(line[j + 1]) ~ /^([ \t]|[-*][ \t])/) continue
      }
      else if (bare(line[i]) !~ /""" + git.message.SINGLE + r"""/) continue
      for (; i <= j; i++) { drop[i] = 1; if (say) words(line[i]) }
      i--
    }
  }
  BEGIN { split("", drop) }'
entries() { awk "$sees"' { line[NR] = $0 } END { sees(line, NR, drop, 1) }'; }
# their numbers, each once
numbers() { sed -n 's/^\([A-Z]*-[0-9]*\).*/\1/p' | sort -u -t- -k1,1 -k2,2n; }
# git merge --squash joins the messages, each line indented by 4, in a file that is there
# while this hook runs, also with -m, and gone after the commit. The file of a squash that
# was given up may still be there: it counts when the commit has a file of the squash.
squash=
file=$(git rev-parse --git-path SQUASH_MSG)
tip=$(sed -n 's/^commit \([0-9a-f]*\)$/\1/p' "$file" 2>/dev/null | sed -n 1p)
if [ -n "$tip" ] && {
  git diff --no-renames --name-only "HEAD...$tip"
  git diff --cached --no-renames --name-only
} 2>/dev/null | sort | uniq -d | grep -q .; then
  squash=$(sed 's/^    //' "$file" | entries)
fi
# what was typed says all
typed=$(printf '%s\n' "$text" | entries)
ids=$(printf '%s\n' "$typed" | numbers)
# git keeps `#` lines when no editor ran (GIT_EDITOR is `:`) or commit.cleanup says so
case "$GIT_EDITOR:$(git config commit.cleanup)" in
  ::* | *:scissors | *:whitespace | *:verbatim) text=$all ;;
esac
# the words of the first line: T-5 and T-5-fix, not T-5x and X-T-5
first() {
  printf '%s\n' "$text" | sed -n 1p | grep -oE '[A-Za-z0-9-]+' |
    sed -n "s/^\($1-[1-9][0-9]*\)\(-.*\)*\$/\1/p" | sort -u
}
# t/T-5 and t/T-5-fix, not t/T-5x
number() { sed -n 's,^t/\(T-[1-9][0-9]*\)\([^A-Za-z0-9].*\)*$,\1,p'; }
from=
if [ -z "$typed" ]; then
  ids=$(first T)
  if [ -z "$ids" ]; then
    from=$(git symbolic-ref --short -q HEAD)
    ids=$(printf '%s\n' "$from" | number)
  else  # git's own words for a merge name branches too
    from=$(printf '%s\n' "$text" | sed -n '1s/^Merge //p' | grep -oE "t/T-[^' ]+")
  fi
fi
stages=
[ -n "$typed$ids" ] || stages=$(first S)
[ -n "$typed$ids$stages$squash" ] || exit 0
# The pm folders of the projects that the commit may be of, as "$@". A project in a
# subfolder has a ledger of its own. Two levels: a search of the whole repo would slow
# each commit, and git does not list a pm/ that is local only.
main=$(git rev-parse --git-common-dir)/..
set --
for pm in "$main"/pm "$main"/*/pm "$main"/*/*/pm; do
  [ -f "$pm/ledger.jsonl" ] || continue
  # A commit is of the projects whose files it changes, as rk trail counts it; one that
  # changes no file may be of any.
  dir=${pm#"$main"/}
  git diff --cached --quiet -- ":(top,literal)${dir%pm}" &&
    ! git diff --cached --quiet && continue
  set -- "$@" "$pm"
done
# no setting of the user puts a number or a colour into the lines
seek() {
  git -c grep.lineNumber=false -c grep.column=false -c color.grep=false grep -ahF "$@"
}
# The lines with the text $1 in the files of the newest 31 weeks of the project $pm. All
# at once: two entries may have one number, and the older line tells of the second one. Of
# a line in an older week nothing is known: the number may then get another entry's id.
lines() {
  (
    CDPATH= cd -P "$pm/ledger" 2>/dev/null || exit
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
    text=$1
    set -- $(ls -d [0-9][0-9][0-9][0-9]/[0-9][0-9]-W[0-9][0-9]-ledger.jsonl 2>/dev/null |
      sort -r | head -31)
    [ $# = 0 ] || seek --no-index -e "$text" -- "$@"
  )
}
# Two entries had the number of a branch, and one got another since: a line in the
# ledger says so. A branch that got its name before that line was here, or is a copy of
# one from elsewhere, may be of either one: no list, but a word on stdout, which git
# shows. It was here when the commit that the branch started from has it; without a
# ledger in that commit (pm/ is not in git), and for a new name, its time decides.
# time=new number=entry of each such line: two computers may both have repaired one
# entry, and of three, two may have given one number to two entries. The entry stands in
# `lines`, in a ledger of weekly files in `ids`.
moves() {
  grep -F "\"ev\": \"renumber\", \"id\": \"$n\"," | sed -n \
    -e 's/^{"ts": "\([^" ]*\)".*"to": "\([A-Z]*-[0-9]*\)", "lines": \["\(.\{8\}\).*/\1=\2=\3/p' \
    -e 's/^{"ts": "\([^" ]*\)".*"f": {"to": "\([A-Z]*-[0-9]*\)"}.*"ids": {.*"'"$n"'": "\(.\{8\}\).*/\1=\2=\3/p'
}
left() {
  { cat "$pm/ledger.jsonl"; lines "\"ev\": \"renumber\", \"id\": \"$n\","; } | moves
}
clear=" "
for b in $from; do
  n=$(printf '%s\n' "$b" | number)
  [ -n "$n" ] || continue
  clear="$clear$n "
  for pm in "$@"; do
    moved=$(left)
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
    file=${pm#"$main"/}/ledger  # and never `:pm/...`: git reads the index then
    [ -n "$start" ] && git cat-file -e "$start:$file.jsonl" 2>/dev/null &&
      here=$(seek -e '"ev": "renumber"' "$start" -- ":(top,literal)$file.jsonl" \
        ":(top,literal)$file" | moves) || start=
    may=
    for x in $moved; do
      if [ -n "$start" ]; then
        case "$(echo $here) " in *"=${x##*=} "*) continue ;; esac
      else
        at=$(git rev-parse --since="${x%%=*}")
        [ "$named" -lt "${at#--max-age=}" ] || continue
      fi
      x=${x%=*}; x=${x#*=}
      case "$may " in *" $x "*) ;; *) may="$may or $x" ;; esac
    done
    [ -n "$may" ] || continue
    echo "rk: no list Ledger:, branch $b may be of $n$may (both were $n): git branch -m" \
      "$b t/${may##* } (or t/$n-a) names it, or write a line Ledger: T-<n>"
    exit 0
  done
done
# whether a project whose ledger is still one file has an entry with the number $n
single() {
  for pm in "$@"; do
    grep -qF "\"ev\": \"add\", \"id\": \"$n\"" "$pm/ledger.jsonl" && return
  done
  return 1
}
# The number $n with its lasting id, as `entries` has it; nothing unless exactly one entry
# has the number. Once an entry left it, a message may mean that one: --amend, a rebase and
# a squash bring old lines here again, and work goes on on old branches. Then none, unless
# the number is that of a branch ($clear), which the loop above found to be of today's.
entry() {
  one=$(for pm in "$@"; do lines "\"$n\": \""; done | awk -v n="$n" '
    { id = substr($0, index($0, "\"" n "\": \"") + length(n) + 5, 16) }
    length(id) < 16 || id ~ /[^0-9a-f]/ { next }
    index($0, "\"ev\": \"renumber\", \"id\": \"" n "\",") { gone[id] = 1 }
    { all[id] = 1 }
    END {
      for (id in all) if (!(id in gone)) { k++; one = id }
      if (k == 1) print one
    }')
  [ -n "$one" ] || return
  single "$@" && return
  # A commit just below, or one that is merged, gives the number an id that no project here
  # knows: work of another computer, whose ledger is not here yet. Each side by itself, and
  # its own line of commits too: many newer ones of the other side would hide it.
  for x in $(for h in HEAD $(git rev-parse -q --verify MERGE_HEAD); do
      git log -50 --format=%B "$h" --
      git log -50 --format=%B --first-parent "$h" --
    done 2>/dev/null | entries | grep "^$n=" | grep -vxF "$n=$one"); do
    [ -n "$(for pm in "$main"/pm "$main"/*/pm "$main"/*/*/pm; do
      lines "\"$n\": \"${x##*=}\""
    done)" ] || return
  done
  case "$clear" in
    *" $n "*) ;;
    *) [ -z "$(for pm in "$@"; do left; done)" ] || return ;;
  esac
  echo "$n=$one"
}
# A commit that names a stage and no task has the stage alone, a squash of many tasks too.
# Else the ids that a squash joined stay as they are.
alone=
for n in $stages; do
  [ -n "$(entry "$@")" ] || single "$@" && alone="$alone $n"
done
[ -n "$typed" ] || ids=$(printf '%s\n' ${alone:-$ids $squash} | numbers)
add=
[ -n "$typed" ] && [ -z "$ids" ] && add=none
for n in $ids; do
  x=$(printf '%s\n' "$typed" | grep "^$n=" | sort -u)
  [ -n "$x" ] || x=$(printf '%s\n' "$squash" | grep "^$n=" | sort -u)
  [ -n "$x" ] || x=$(entry "$@")
  add="$add ${x:-$n}"
done
add=$(echo $add)
[ -n "$add" ] || exit 0
# The list goes below the last line of the text, after a blank line, and what named the
# entries before goes. A last paragraph of trailers (git's own rule for one) it joins, so
# that git still reads those. A line like https://... is one to git before 2.56: beside
# others it does no harm, alone it is text. To a newer git it is always text: url is empty
# then.
url=$(printf 'x\n\nhttps://a\n' | git interpret-trailers --parse)
# First input: the text; second: the file. BINMODE: Windows' awk would drop each \r.
printf '%s\n' "$text" |
  awk -v BINMODE=3 -v add="$add" -v cut="$cut" -v url="$url" "$sees"'
  NR == FNR { body[NR] = $0; size = NR; next }
  $0 ~ cut { diff = 1 }
  !diff { own = FNR }
  { line[FNR] = $0 }
  END {
    sees(body, size, drop)
    for (i = 1; i <= size; i++) {
      s = bare(body[i])
      if (i in drop) continue
      if (s == "") { gap = 1; continue }
      if (gap) { par = 1; good = bad = signed = gap = 0 }
      if (s ~ /^(Signed-off-by: |\(cherry picked from commit )/) { good++; signed = 1 }
      else if (url == "" && s ~ /^[A-Za-z0-9-]+:\/\//) bad++
      else if (s ~ /^[A-Za-z0-9-]+:/) good += (s ~ /^[^:]*:[ \t]/)
      else if (!good || s !~ /^[ \t]/) bad++
      last = s
    }
    split("", drop)
    sees(line, own, drop)
    for (i = 1; i <= own; i++) if (!(i in drop) && bare(line[i]) == last) at = i
    if (last == "" || !at) exit 1
    # git signs off below the list: there it stays, or each --amend -s adds one more
    for (i = at; bare(line[i]) ~ /^Signed-off-by: /; i--) ;
    if (i in drop) at = i
    for (i = 1; i <= FNR; i++) {
      if (i in drop) gone = 1
      else {
        if (bare(line[i]) == "") { if (gone && empty) continue; empty = 1 }
        else gone = empty = 0
        print line[i]
      }
      if (i != at) continue
      if (!(par && good && (!bad || signed && good * 3 >= bad))) print ""
      print (add == "none" ? "Ledger: none" : "Ledger:")
      n = add == "none" ? 0 : split(add, new, " ")
      for (k = 1; k <= n; k++) {
        if (sub(/=/, " (", new[k])) new[k] = new[k] ")"
        print "  - " new[k]
      }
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

# hook/guard/commit.py reads it here. Of the ledger only message.py is loaded with this
# file: most hook calls need no more
named: Callable[[str], list[str] | None] = git.message.named

# ---- the commit hook ----------------------------------------------------------------

State = Literal["ok", "old", "missing", "foreign", "no-git"]


class Hook(NamedTuple):
    """The commit hook of a clone: "ok"; "old": the copy of an older rk works, rk can
    renew it; "missing": rk can install it; "foreign": only the user can (another hook,
    or core.hooksPath is set); "no-git"."""

    state: State
    path: Path | None  # the user's hook file as in `_places`; None without git

    def renewable(self) -> bool:
        """Whether rk sync --write helps."""
        return self.state in ("missing", "old")

    def said(self, missing: str, old: str) -> str:
        """The one sentence for the user, "" when there is nothing to do. What rk can
        do itself each command says in its own words, `missing` and `old`."""
        if self.state == "foreign":
            return foreign_line(self.path)
        return {"missing": missing, "old": old}.get(self.state, "")


def task_of(branch: str) -> str:
    """The number that a branch is of by its name, as `number` in HOOK has it: T-5 for
    t/T-5 and t/T-5-fix, "" for t/T-5x and any other."""
    m: re.Match[str] | None = re.match(r"t/(T-[1-9][0-9]*)(?![A-Za-z0-9])", branch)
    return m[1] if m else ""


def _text(path: Path) -> str | None:
    """The text of the file, None when it cannot be read."""
    try:
        return path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return None


def rev_parse(at: Path, *args: str) -> list[str]:
    """The lines git rev-parse answers, [] when it refuses or git cannot run."""
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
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
    top: list[str] = rev_parse(at, "--show-toplevel")
    out: list[str] = rev_parse(  # from the top: a relative core.hooksPath starts there
        Path(top[0]), "--git-common-dir", "--git-path", "hooks/commit-msg"
    ) if top else []
    if len(out) != 2:
        return None
    common, hook = (Path(os.path.normpath(Path(top[0]) / x)) for x in out)
    if hook.parent.name == "_" and _husky(hook.parent.parent / hook.name):
        hook = hook.parent.parent / hook.name  # husky writes the files in `_` anew
    own: bool = hook.parent.resolve() == (common / "hooks").resolve()
    return hook, common / COPY, own


def hook_state(repo: Path) -> Hook:
    """The commit hook of the clone `repo` as it is now."""
    found: tuple[Path, Path, bool] | None = _places(repo)
    if found is None:
        return Hook("no-git", None)
    hook, copy, own = found
    text: str | None = _text(hook)
    if text is None:
        free: bool = own and not os.path.lexists(hook)
        return Hook("missing" if free else "foreign", hook)
    # git skips a file that is not executable; husky does not
    runs: bool = _husky(hook) or os.access(hook, os.X_OK)
    calls: bool = any(
        COPY in x and not x.lstrip().startswith("#") for x in text.splitlines()
    )
    if text == SHIM or (calls and runs):
        return Hook(_copy_state(copy) if runs else "missing", hook)
    if runs and OURS in text and COPY not in text:  # HOOK itself, tracked in the repo
        return Hook("ok", hook)
    return Hook("foreign", hook)


def _copy_state(copy: Path) -> State:
    """"ok", "old" or "missing" as in `Hook`, for rk's copy of HOOK. OURS is in
    every text rk ever wrote there: a file without it is none of rk's."""
    text: str = _text(copy) or ""
    if text == HOOK:
        return "ok"
    return "old" if OURS in text else "missing"


def foreign_line(hook: Path | None) -> str:
    """What the user adds to a hook of their own, so that it calls rk's."""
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
    write: Callable[[Path, str], None] = project.place.write_utf8
    before: State = hook_state(repo).state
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
    after: State = hook_state(repo).state
    if after == "foreign":
        return [foreign_line(hook), *lines]
    if before != after:
        lines.insert(0, f"commit hook: installed, {hook} adds the list Ledger:")
    return lines


def _start(repo: Path) -> list[str]:
    """`trail_since` in pm/config.json, set once: rk trail judges no older commit. A
    linked worktree without the file: its own when pm/ is in git (it arrives with the
    merge, T-566), the main checkout's when pm/ is local only."""
    cfg: dict[str, object] = project.config.read_config(repo)
    if "trail_since" in cfg:
        return []
    now: str = datetime.now().astimezone().isoformat(timespec="seconds")
    own: bool = cfg["pm"] == "tracked" or (repo / CONFIG).exists()
    at: Path = repo if own else project.place.main_checkout(repo)
    (at / CONFIG).parent.mkdir(exist_ok=True)
    text: str = json.dumps({**cfg, "trail_since": now}, indent=2, ensure_ascii=False)
    project.place.write_utf8(at / CONFIG, text + "\n")
    return [f"trail: starts now ({CONFIG}, trail_since {now})"]
