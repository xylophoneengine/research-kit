#!/usr/bin/env bash
# Release gate over the commits about to be published. Stops at the first
# failure with a one-line reason. Run from any worktree of this repo.
#   bash scripts/release_check.sh [--reuse] [--anon-done] [--landing | --rules] [--all | REV-LIST-ARGS]
# Default range: what a push of this branch to its upstream would send
# (@{upstream}..HEAD); without an upstream origin/main..HEAD, the commits since
# the last release (a release is a merge commit from dev on main plus a tag,
# D-693). --all: all history of HEAD, whatever the default.
# The pre-push hook (scripts/githooks/pre-push) passes exactly the pushed range.
# Checks, in order:
#   1. version: all three plugin.json of research-kit (adapters/plugin/.claude-plugin,
#      .codex-plugin and the root one for Vibe) equal src/research_kit/VERSION; an adapter changed under
#      adapters/<name>/ (src/research_kit/ and the root pyproject.toml count for
#      plugin) has a
#      plugin.json version that differs from origin/main's (none there: skipped, logged).
#      --landing (DB-280: a task lands on dev, the bump comes with the release)
#      skips this bump rule, says so in one line and writes no stamp; all else runs.
#      --rules (D-695: before a push of dev, whose suites GitHub runs) is --landing
#      without the suites of 6; it writes no suite marker either
#   2. stamp: a changed template file with a stamp line has a new stamp, compared
#      with the newest commits the range builds on (the last release, not an
#      older commit that a merged branch started from); a range that builds on
#      none (--all, a branch that shares no history): with origin/main
#   3. size: the AGENTS.md of each setup (git policy, mode, pm) is at most 24,576
#      bytes (D-295); checked in 6a, here only that the template is there
#   4. the plugin holds no core file (skills/research-kit/{scripts,template,ui})
#      and no hook, hooks.json, command, skill, template file, packaged guide
#      (src/research_kit/guides), README or guide page names one by path (rk.py,
#      scripts/ledger/search/lookup.py): they call rk
#   5. anon check (scripts/anon_check.sh) over the range, allowlist read
#      from the tip being checked, not from the working tree. --anon-done
#      skips it: only the pre-push hook passes it, right after its own anon
#      check of the same push, and only for a ref the remote already has (the
#      range holds every commit the push sends, plus the ref names), so one
#      push scans once; a new remote ref (tag, first main) scans twice
#  5a. ruff check and pyrefly check (settings: the tip's pyproject.toml), on the
#      export of 6, in every mode. A tool that is not installed (a GUI client's
#      PATH) is skipped with a warning, never refused. RK_RUFF and RK_PYREFLY
#      name other programs than ruff and pyrefly
#  5b. the order of the code folders (scripts/layers.py, the tip's, on the export
#      of 6, in every mode): no file uses what stands above it, no circle of files
#   6. every test-*.sh / test_*.py under tests/ (D-718; one anywhere else
#      fails the gate: it would never run), run on an
#      export of the range's tip commit (not the working tree); run a second
#      time with /bin/bash and /usr/bin/python3 in a bare environment when
#      those differ from the bash and python3 on PATH. Suites run side by side,
#      RK_GATE_JOBS at a time (default the CPU count, at most 6; 1 = one after
#      another); a failing suite shows its whole output and ends the others.
#      A tree whose 6a and 6 passed before skips both in one line (suite markers)
#  6a. the plain-shell proof (0.3.2 W9, D-418) on the same export, before the
#      suites: part 1 runs a stage from open to stage-close under RK_HARNESS=none
#      in a temp repo, part 2 scans the template and `rk guide <topic> --for none`
#      for Claude Code names, part 3 is the size check (3) of the AGENTS.md written
#      for each setup (scripts/plainshell.py); a tip with
#      no rk core (the gate's own test repos) skips it with a line
#   7. claude plugin validate for the marketplace and each plugin (skipped
#      with a warning when the claude binary is absent)
# Each suite's line ends with its duration in whole seconds.
# Pass stamps (DB-217): a PASS writes a stamp, <git common dir>/rk-gate/<key>
# (shared by all worktrees, in no tracked file). The key hashes every input that
# decides the result: the range's commits with its boundary (base and tip, so
# the tree the suites run on), origin/main, the annotated tags that point into
# the range, the denylist and the gate scripts (release_check.sh, anon_check.sh,
# anon_check.py as run), the paths and versions of the system bash and python3
# (/bin/bash, /usr/bin/python3, or RK_SYSTEM_BASH, RK_SYSTEM_PYTHON). No stamp from a FAIL,
# from a --landing run, from a working tree with changes
# to tracked files or whose tree is not the tip's, or from a run that skipped
# the system pass, ruff, pyrefly or plugin validate. --reuse (the pre-push hook passes it): when
# the stamp exists, say so in one line and exit 0 without checking. Force the
# full run: RK_GATE_FULL=1 (e.g. RK_GATE_FULL=1 git push). Not in the key: the
# versions of the tools on PATH (bash, python3, ruff, pyrefly, claude; the PATH
# of a GUI client differs from the terminal's); a stamp vouches for the tools on
# PATH of the run that wrote it.
# Suite markers (DB-279): a run whose 6a and suite runs all passed, the system
# pass included, writes <git common dir>/rk-gate/suites-<key>, from a dirty
# working tree or --landing too (the suites run on the export). The key hashes
# the tip's tree (not its commits: a release merge has the tree of the dev
# commit that passed), the passes, the paths and versions of the system tools
# and of bash and python3 on PATH, the paths of git, node, jq and claude on PATH
# (a suite skips its cases without them), and release_check.sh. A run whose key
# has a marker skips 6a and 6 in one line and may still stamp; RK_GATE_FULL=1
# runs them. Not in the key: the versions of git, node, jq and claude, other
# tools, HOME, TMPDIR.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
fail() { echo "release_check: FAIL $*" >&2; exit 1; }
cd "$(git rev-parse --show-toplevel)"
git rev-parse -q --verify 'origin/main^{commit}' >/dev/null ||
  fail "no origin/main ref to compare with (git fetch origin)"
reuse=""
anon=1
landing=""
rules=""
while :; do
  case "${1:-}" in
    --reuse) reuse=1 ;;
    --anon-done) anon="" ;;
    --landing) landing=1 ;;
    --rules) landing=1 rules=1 ;;
    *) break ;;
  esac
  shift
done
if [ "${1:-}" = --all ]; then
  [ $# -eq 1 ] || fail "--all takes no range"
  set -- HEAD
elif [ $# -eq 0 ]; then
  up="$(git rev-parse -q --symbolic-full-name '@{upstream}' 2>/dev/null)" || up=""
  set -- "${up:-origin/main}..HEAD"
fi
count="$(git rev-list --count "$@")" || fail "bad range: $*"
if [ "$count" -eq 0 ]; then
  echo "release_check: no commits in range ($*), nothing to check"
  exit 0
fi
tip="$(git rev-list --topo-order --max-count=1 "$@")"
echo "release_check: $count commits ($*), tip ${tip:0:8}"
[ -z "$landing" ] ||
  echo "release_check: landing run (--landing): every check but the version bump rule, no stamp"

# pass stamp (DB-217, header): the key, then --reuse, then may this run write one
common="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
deny="${ANON_DENYLIST:-${common%/*}/docs/private/denylist.txt}" # as anon_check.py finds it
# the system tools of the second pass (6); tests and the key see them here
sys_bash="${RK_SYSTEM_BASH:-/bin/bash}"
sys_py="${RK_SYSTEM_PYTHON:-/usr/bin/python3}"
systools() { # their paths and versions, for the stamp key and the suite marker key
  echo "$sys_bash $sys_py" # an override is another pass than the hook runs
  { "$sys_py" -V 2>&1 || echo "no $sys_py"; }
  { "$sys_bash" --version 2>&1 || echo "no $sys_bash"; } | sed -n 1p
}
key="$({
  echo "release_check stamp 1"
  systools
  git rev-list --boundary "$@"
  git rev-parse origin/main
  git for-each-ref --format='%(objecttype) %(*objectname) %(objectname) %(refname)' refs/tags |
    awk 'NR == FNR { c[$1]; next } $1 == "tag" && $2 in c' <(git rev-list "$@") -
  if [ -f "$deny" ]; then git hash-object "$deny"; else echo "no denylist"; fi
  git hash-object "$here/release_check.sh" "$here/anon_check.sh" "$here/anon_check.py"
} | git hash-object --stdin)"
stamp="$common/rk-gate/$key"
if [ -n "$reuse" ] && [ -z "${RK_GATE_FULL:-}" ] && [ -s "$stamp" ]; then
  echo "release_check: PASS reused: stamp ${key:0:12} $(cat "$stamp"); RK_GATE_FULL=1 runs it in full"
  exit 0
fi
nostamp="" # why this run writes no stamp
[ -z "$(git status --porcelain --untracked-files=no)" ] || nostamp="the working tree has changes"
[ -n "$nostamp" ] || [ "$(git rev-parse 'HEAD^{tree}')" = "$(git rev-parse "$tip^{tree}")" ] ||
  nostamp="the working tree is not the tip's tree"
[ -z "$landing" ] || nostamp="${nostamp:+$nostamp, }landing run"

# 1. version rule
version() { # <rev:path> -> version, or nothing if the file is absent there
  git show "$1" 2>/dev/null |
    python3 -I -c 'import json, sys; print(json.load(sys.stdin)["version"])' \
      2>/dev/null || true
}
corev="$(git show "$tip:src/research_kit/VERSION" 2>/dev/null | sed -n 1p | tr -d '[:space:]' || true)"
rkv="$(version "$tip:adapters/plugin/.claude-plugin/plugin.json")"
if [ -n "$rkv" ]; then # the core's VERSION is the one source, the plugin copies it
  [ -n "$corev" ] || fail "src/research_kit/VERSION is missing or empty at the tip"
  [ "$rkv" = "$corev" ] ||
    fail "adapters/plugin/.claude-plugin/plugin.json has version $rkv but src/research_kit/VERSION has $corev"
fi
cxv="$(version "$tip:adapters/plugin/.codex-plugin/plugin.json")"
if [ -n "$cxv" ] && [ "$cxv" != "$corev" ]; then # the Codex manifest copies it too
  fail "adapters/plugin/.codex-plugin/plugin.json has version $cxv but src/research_kit/VERSION has $corev"
fi
rtv="$(version "$tip:adapters/plugin/plugin.json")"
if [ -n "$rtv" ] && [ "$rtv" != "$corev" ]; then # the root manifest (Vibe, Codex's hooks pointer) copies it too
  fail "adapters/plugin/plugin.json has version $rtv but src/research_kit/VERSION has $corev"
fi
# src/research_kit/ and the root pyproject.toml (entry point, package data) are
# the core of the plugin research-kit (adapters/plugin): a change there is a
# change of it. A landing run (header) checks no adapter for a bump.
adapters=""
[ -n "$landing" ] ||
  adapters="$(git log --format= --name-only --diff-merges=first-parent "$@" |
    sed -n -e 's#^adapters/\([^/]*\)/.*#\1#p' \
      -e 's#^src/research_kit/.*#plugin#p' -e 's#^pyproject\.toml$#plugin#p' |
    sort -u)"
for a in $adapters; do
  pj="adapters/$a/.claude-plugin/plugin.json"
  new="$(version "$tip:$pj")"
  old="$(version "origin/main:$pj")"
  if [ -n "$new" ] && [ -z "$old" ]; then # m8: a move release (plugins/ -> adapters/, claude-code/ -> plugin/)
    echo "release_check: $pj has no version on origin/main (new path), version bump rule skipped for it"
    continue
  fi
  [ -n "$new" ] && [ -n "$old" ] || continue # adapter removed, or no plugin.json
  [ "$new" != "$old" ] ||
    fail "adapters/$a changed (src/research_kit/ and pyproject.toml count for plugin) but $pj still has version $new, as on origin/main"
done
echo "release_check: version ok"

# 2. stamp rule (stamp line format: STAMP_RE in src/research_kit/scripts/ledger/constants.py)
tpl=src/research_kit/template
stamp() { # <rev:path> -> stamp line, or nothing
  git show "$1" 2>/dev/null |
    grep -m1 -oE '<!-- (research-kit|research-kit-kind [^ ]+): [^ ]+ -->' || true
}
# only the newest commits the range builds on: a merged branch may start at an
# older one, against which the stamp of this release is no news
bases="$(git rev-list --boundary "$@" | sed -n 's/^-//p')"
[ -z "$bases" ] || bases="$(git merge-base --independent $bases)"
[ -n "$bases" ] || bases=origin/main
for base in $bases; do
  for f in $(git diff --name-only "$base" "$tip" -- "$tpl"); do
    new="$(stamp "$tip:$f")"
    old="$(stamp "$base:$f")"
    [ -n "$new" ] && [ -n "$old" ] || continue # no stamp line, or file added
    [ "$new" != "$old" ] || fail "$f changed but its stamp is still $new"
  done
done
echo "release_check: stamps ok"

# 3. size rule (D-295): Codex reads 32 KiB of AGENTS.md, the project appendix needs room
max=24576
size="$(git show "$tip:$tpl/AGENTS.md" 2>/dev/null | wc -c | tr -d '[:space:]' || true)"
[ -n "$size" ] && [ "$size" -gt 0 ] || fail "$tpl/AGENTS.md is missing or empty at the tip"
if git cat-file -e "$tip:src/research_kit/scripts/rk.py" 2>/dev/null; then
  echo "release_check: size: checked per setup with the plain-shell proof (6a)"
else # the gate's own test repos: no rk core to write the setups' texts with
  [ "$size" -le "$max" ] || fail "$tpl/AGENTS.md is $size bytes, over $max"
  echo "release_check: size ok"
fi

# 4. the plugin holds no copy of the core and names no core file by path (D-276):
# the hooks and texts call rk. A core module name starts at a word edge, so
# framework.py is no hit. tests/ is not scanned: the suites feed such names to the
# code under test as data (D-302).
p=adapters/plugin
held="$(git ls-tree -r --name-only "$tip" -- $p/skills/research-kit/scripts \
  $p/skills/research-kit/template $p/skills/research-kit/ui)"
[ -z "$held" ] || {
  printf '%s\n' "$held" >&2
  fail "$p holds core files (the core lives in src/research_kit)"
}
core='(rk|(ledger|hook|agents|kit)([/_][a-z_]+)*|lookup|index|story|trace|notes|server|vectors|semantic|session|start_text|harness|guide|plainshell|brief|commits)' # the modules of src/research_kit/scripts
hits="$(git grep -n -I -E "(^|[^[:alnum:]_])$core\\.py|skills/research-kit/(scripts|template|ui)" "$tip" -- \
  $p/hooks $p/skills "$tpl" src/research_kit/guides README.md guide | sed "s/^$tip://" || true)"
[ -z "$hits" ] || {
  printf '%s\n' "$hits" >&2
  fail "a core module or core folder is named by path (hits above): call rk"
}
echo "release_check: core paths ok"

# 5. anon check
if [ -n "$anon" ]; then
  bash "$here/anon_check.sh" --allow-from "$tip" "$@" || fail "anon check (hits above)"
else
  echo "release_check: anon check done by the pre-push hook for this push"
fi

# 6. suites, on an export of the tip
work="$(mktemp -d)"
pids="" # the running suites (6), as <pid>:<start>:<job>:<pass>:<suite>
stop() { # end every running suite with all its processes (each has its own group)
  local j
  for j in $pids; do kill -- "-${j%%:*}" 2>/dev/null || true; done
  for j in $pids; do wait "${j%%:*}" 2>/dev/null || true; done
}
trap '{ stop; } 2>/dev/null; rm -rf "$work"' EXIT
mkdir "$work/tree"
# through a file, no pipe: tar stops reading at the archive's end mark, and a git
# that still writes then dies (exit 141, seen on GitHub's Mac)
git archive -o "$work/tip.tar" "$tip"
tar -xf "$work/tip.tar" -C "$work/tree"
# Second pass with the system tools (macOS: bash 3.2, Python 3.9). Why: a
# push from a GUI client runs the hook with them, and they found bugs that
# every run with the tools on PATH had passed. Tests may point these elsewhere
# (sys_bash and sys_py are set before the stamp key, which holds them).
passes="path"
sysskip="" # set when the system pass is skipped: no stamp, no suite marker
if [ ! -x "$sys_bash" ] || [ ! -x "$sys_py" ]; then
  echo "release_check: no $sys_bash or $sys_py, system pass SKIPPED"
  nostamp="${nostamp:+$nostamp, }system pass skipped"
  sysskip=1
elif [ "$(command -v bash)" -ef "$sys_bash" ] &&
  [ "$(command -v python3)" -ef "$sys_py" ]; then
  echo "release_check: bash and python3 on PATH are the system ones, one pass"
else
  passes="path system"
fi
# suite marker (DB-279, header), read here while git still sees the repo
tree="$(git rev-parse "$tip^{tree}")"
mark="$common/rk-gate/suites-$({
  echo "release_check suites 1"
  echo "$tree"
  echo "$passes"
  systools
  # bash and python3 run the suites; without git, node, jq or claude some suites skip
  for t in bash python3 git node jq claude; do command -v "$t" || echo "no $t"; done
  { python3 -V 2>&1 || echo "no python3"; }
  { bash --version 2>&1 || echo "no bash"; } | sed -n 1p
  git hash-object "$here/release_check.sh"
} | git hash-object --stdin)"
reused="" # when this tree passed 6a and 6: what the marker says
[ -n "${RK_GATE_FULL:-}" ] || [ ! -s "$mark" ] || reused="$(cat "$mark")"
# A hook of a linked worktree gets GIT_DIR etc.; the suites' own git calls
# would then write into the pushing repo. From here on, no inherited repo.
unset $(git rev-parse --local-env-vars)
cd "$work/tree"
# 5a. the linters (header)
lint() { # lint <name> <program> <args...>
  local name="$1"
  shift
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "release_check: WARNING $name not found, $name check SKIPPED" >&2
    nostamp="${nostamp:+$nostamp, }$name skipped"
    return 0
  fi
  # another program under that name would find nothing, and the stamp would vouch for it
  case "$("$1" --version 2>/dev/null)" in
    "$name "*) ;;
    *) fail "$name check: $1 --version does not answer as $name" ;;
  esac
  "$@" >"$work/log" 2>&1 || {
    cat "$work/log" >&2
    fail "$name check (its output above)"
  }
  echo "release_check: $name ok"
}
lint ruff "${RK_RUFF:-ruff}" check --no-cache
lint pyrefly "${RK_PYREFLY:-pyrefly}" check
# 5b. the order of the code folders (header)
if [ -f scripts/layers.py ]; then
  python3 -I scripts/layers.py . >"$work/log" 2>&1 || {
    cat "$work/log" >&2
    fail "layers check (its output above)"
  }
  echo "release_check: layers ok"
else # the gate's own test repos
  echo "release_check: no scripts/layers.py at the tip, layers check skipped"
fi
# 6a. plain-shell proof (W9, header): each part prints its hits or failed steps
if [ -n "$reused" ]; then
  echo "release_check: suites skipped: tree ${tree:0:12} passed them $reused; RK_GATE_FULL=1 runs them"
elif [ -f src/research_kit/scripts/rk.py ]; then
  for part in scenario scan size; do
    python3 -I scripts/plainshell.py "$part" 2>&1 |
      sed 's/^/release_check: /' || fail "plain-shell $part (above)"
  done
else
  echo "release_check: no src/research_kit/scripts/rk.py at the tip, plain-shell proof skipped"
fi
tests="$([ ! -d tests ] ||
  find tests -type f \( -name 'test-*.sh' -o -name 'test_*.py' \) | sort)"
# a suite outside tests/ would never run: the gate fails instead (0.3.2 B2)
lost="$(find . -type f \( -name 'test-*.sh' -o -name 'test_*.py' \) -not -path '*/node_modules/*' |
  sed 's#^\./##' | sort | comm -23 - <(printf '%s\n' "$tests"))"
[ -z "$lost" ] || {
  printf '%s\n' "$lost" >&2
  fail "a test suite lies outside tests/ (above): the gate would not run it"
}
[ -z "$reused" ] || tests="" # this tree passed them (marker, above): none runs
[ -z "$rules" ] || {
  echo "release_check: --rules: the test suites do not run"
  tests=""
}
# Suites run side by side (DB-223): RK_GATE_JOBS at a time, by default the CPU
# count, at most 6 (DB-279); RK_GATE_JOBS=1 runs them one after another. Both passes share
# one pool, a suite's two runs next to each other, so the slowest suite starts at
# once in both. Each run has its own process group (a failure or an interrupt
# ends whole suites, servers included), its own TMPDIR and XDG_CACHE_HOME (no
# temp or cache folder shared between suites; HOME stays, a PATH shim may need
# it) and its own log: a suite's output is one block, shown in full when it
# fails. Lines come in the order the suites end. The gate fails unless every run
# started ended well and their number is suites x passes.
jobs="${RK_GATE_JOBS:-}"
if [ -z "$jobs" ]; then
  jobs="$(getconf _NPROCESSORS_ONLN 2>/dev/null || true)"
  case "$jobs" in '' | *[!0-9]*) jobs=2 ;; esac
  [ "$jobs" -le 6 ] || jobs=6
fi
# no leading zero: bash reads 08 as octal, and the loop below then dies silently
case "$jobs" in '' | 0* | *[!0-9]*) fail "RK_GATE_JOBS=$jobs: give a whole number, 1 or more, no leading zero" ;; esac
start() { # start <job> <pass> <suite>: run it in the background
  local d="$work/job/$1" run
  mkdir -p "$d/tmp" "$d/cache"
  case "$2:$3" in
    path:*.py) run=(python3 -I "$3") ;;
    path:*) run=(bash "$3") ;;
    *.py) run=(env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin HOME="$HOME" TMPDIR="$d/tmp" \
      XDG_CACHE_HOME="$d/cache" "$sys_py" -I "$3") ;;
    *) run=(env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin HOME="$HOME" TMPDIR="$d/tmp" \
      XDG_CACHE_HOME="$d/cache" "$sys_bash" "$3") ;;
  esac
  set -m # job control only here: the run gets its own process group
  TMPDIR="$d/tmp" XDG_CACHE_HOME="$d/cache" "${run[@]}" >"$d/log" 2>&1 </dev/null &
  set +m
  pids="$pids $!:$SECONDS:$1:$2:$3"
}
reap() { # reap <n>: wait until at most n suites run; a line for each that ended
  local max="$1" j p s0 n pass t rc tag left
  while :; do
    left=""
    for j in $pids; do
      IFS=: read -r p s0 n pass t <<<"$j"
      if kill -0 "$p" 2>/dev/null; then
        left="$left $j"
        continue
      fi
      rc=0
      wait "$p" || rc=$?
      tag=""
      [ "$pass" = path ] || tag=" ($pass)"
      if [ "$rc" -ne 0 ]; then
        cat "$work/job/$n/log" >&2
        fail "suite $t$tag after $((SECONDS - s0)) s (its output above)"
      fi
      echo "release_check: suite ok $t$tag $((SECONDS - s0)) s"
      ok=$((ok + 1))
    done
    pids="$left"
    set -- $pids
    [ $# -gt "$max" ] || return 0
    sleep 0.2 2>/dev/null || sleep 1
  done
}
n=0  # runs started
ok=0 # runs that ended well
pa=($passes)
want=$(($(printf '%s\n' "$tests" | grep -c . || true) * ${#pa[@]})) # suites x passes
[ "$want" -eq 0 ] || echo "release_check: suite runs: $want, at most $jobs at a time"
while read -r t <&3; do
  [ -n "$t" ] || continue
  for pass in $passes; do
    n=$((n + 1))
    reap $((jobs - 1))
    start "$n" "$pass" "$t"
  done
done 3<<EOF
$tests
EOF
reap 0
# defence in depth: a loop that died silently (an arithmetic error discards it without
# set -e noticing) must never pass, nor stamp
{ [ "$ok" -eq "$n" ] && [ "$n" -eq "$want" ]; } ||
  fail "suite count: $ok ok, $n started, $want expected (the suite loop was cut short)"
# the suite marker (above): every run passed; a run without the system pass writes none
if [ -z "$reused$sysskip$rules" ]; then
  { mkdir -p "${mark%/*}" &&
    echo "$(date '+%Y-%m-%d %H:%M %Z') in a run over $* (tip ${tip:0:8})" >"$mark.$$" &&
    mv "$mark.$$" "$mark"; } 2>/dev/null ||
    echo "release_check: WARNING no suite marker: cannot write $mark" # costs a rerun only
fi

# 7. plugin validate
if command -v claude >/dev/null 2>&1; then
  for d in . adapters/*/; do
    [ -d "$d/.claude-plugin" ] || continue # marketplace (.) and each plugin
    claude plugin validate "$d" >"$work/log" 2>&1 || {
      tail -n 20 "$work/log" >&2
      fail "claude plugin validate $d"
    }
    echo "release_check: validate ok $d"
  done
else
  echo "release_check: WARNING claude binary not found, plugin validate SKIPPED" >&2
  nostamp="${nostamp:+$nostamp, }plugin validate skipped"
fi
if [ -n "$nostamp" ]; then
  echo "release_check: PASS (no stamp: $nostamp)"
  exit 0
fi
if mkdir -p "${stamp%/*}" &&
  echo "written $(date '+%Y-%m-%d %H:%M %Z') by a run over $* (tip ${tip:0:8})" >"$stamp.$$" &&
  mv "$stamp.$$" "$stamp"; then
  echo "release_check: PASS, stamp ${key:0:12} written (the pre-push hook reuses it)"
else # the checks passed; a stamp that cannot be written only costs a rerun
  echo "release_check: PASS (WARNING no stamp: cannot write $stamp)"
fi
