#!/usr/bin/env bash
# Tests for release_check.sh, anon_check.sh and githooks/pre-push. Builds
# throwaway repos under mktemp -d. Invented denylist terms only; fake leaks
# are assembled at run time so this file itself stays clean.
set -euo pipefail
S="$(cd "$(dirname "$0")/../scripts" && pwd)"
# made first and checked: `cd ""` stays where it is in bash 3.2, and the trap would then
# remove the current folder
MADE="$(mktemp -d)" && [ -n "$MADE" ] || exit 1
readonly MADE
trap 'rm -rf -- "$MADE"' EXIT
T="$(cd "$MADE" && pwd -P)"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=pat GIT_AUTHOR_EMAIL=pat@example.invalid
export GIT_COMMITTER_NAME=pat GIT_COMMITTER_EMAIL=pat@example.invalid
unset ANON_DENYLIST || true
# the gate's own knobs, inherited when the gate runs this suite: the cases set them
unset RK_GATE_FULL RK_GATE_JOBS RK_SYSTEM_BASH RK_SYSTEM_PYTHON RK_RUFF RK_PYREFLY || true
unset $(git rev-parse --local-env-vars) # never act on a caller's repo
mkdir "$T/bin" # stub, so plugin validate runs without a real claude
printf '#!/bin/sh\nexit 0\n' >"$T/bin/claude"
chmod +x "$T/bin/claude"
# stand-ins for the linters, so this suite needs neither: each has a finding where
# the checked tip holds a file finding-<name>
for t in ruff pyrefly; do
  printf '#!/bin/sh\n[ "$1" != --version ] || { echo "%s 1.0"; exit 0; }\n[ ! -f finding-%s ] || { echo "%s: a finding"; exit 1; }\n' "$t" "$t" "$t" >"$T/bin/$t"
  chmod +x "$T/bin/$t"
done
export PATH="$T/bin:$PATH"

passed=0
failed=0
# expect <0|1|2|nz> <ERE the output must match, or -> <name> <cmd...>
# (no `printf | grep -q` in this file: grep stops at its match, and with pipefail a
# printf that still writes then counts as an error, now and then on a busy machine)
expect() {
  local want="$1" pat="$2" name="$3" out rc=0
  shift 3
  out="$("$@" 2>&1)" || rc=$?
  if { [ "$want" = nz ] && [ "$rc" -ne 0 ]; } || [ "$want" = "$rc" ]; then
    if [ "$pat" = - ] || grep -qE -- "$pat" <<<"$out"; then
      passed=$((passed + 1))
      return 0
    fi
  fi
  failed=$((failed + 1))
  echo "FAIL: $name (exit $rc, want $want, pattern $pat)"
  printf '%s\n' "$out" | tail -n 15 | sed 's/^/    /'
}
put() { # <file> <text>: write and stage
  mkdir -p "$(dirname "$1")"
  printf '%s\n' "$2" >"$1"
  git add -A
}
commit() { # <file> <text> <message>
  put "$1" "$2"
  git commit -qm "$3"
}
branch() { git checkout -q -B "$1" origin/main; }
bump() { # <version>: plugin.json of research-kit and the core's VERSION, staged
  put adapters/plugin/.claude-plugin/plugin.json \
    "{\"name\": \"research-kit\", \"version\": \"$1\"}"
  put src/research_kit/VERSION "$1"
}
anon() { bash scripts/anon_check.sh "$@"; }
gate() { bash scripts/release_check.sh "$@"; }
fgate() { RK_GATE_FULL=1 gate "$@"; } # suites run even on a tree that passed them (DB-279)

# base repo: what origin/main already has
R="$T/repo"
TPL=src/research_kit/template
git init -q -b main "$R"
cd "$R"
mkdir -p scripts/githooks docs/private
cp "$S/release_check.sh" "$S/anon_check.sh" "$S/anon_check.py" scripts/
cp "$S/githooks/pre-push" scripts/githooks/
DEMO="demo@""corp.example.org" # assembled, so this file holds no address
printf '%s\n' '# test identity' 'pat@example.invalid' '# accepted example' "$DEMO" \
  >scripts/anon_allow.txt
printf 'docs/\n' >.gitignore
printf '# invented terms\nzorblax\nquuxington\nblue heron farm\n' >docs/private/denylist.txt
put adapters/plugin/.claude-plugin/plugin.json '{"name": "research-kit", "version": "0.1.0"}'
put src/research_kit/VERSION '0.1.0'
put "$TPL/AGENTS.md" '<!-- research-kit: 2026-01-01a -->'
printf 'rule one\n' >>"$TPL/AGENTS.md"
commit notes.txt 'plain notes' 'base'
git update-ref refs/remotes/origin/main HEAD

# clean range passes the whole gate
branch clean
commit notes.txt 'more plain notes' 'notes: more'
expect 0 'release_check: PASS' 'clean range passes' gate
expect 0 'release_check: no src/research_kit/scripts/rk.py at the tip, plain-shell proof skipped' \
  'no rk core at the tip: the plain-shell proof (W9) is skipped with a line' fgate
expect 0 'anon_check: clean' 'clean range, explicit range' anon origin/main..HEAD

# denylisted term in content, message, file name; output never repeats it
branch content
commit notes.txt 'we used ZorBlax here' 'notes: tool'
expect 1 'HIT denylist .* notes.txt:1: we used <denylist:2> here' 'term in content' anon
expect nz 'FAIL anon check' 'gate stops on anon hit' gate
if grep -qi zorblax <<<"$(anon 2>&1)"; then
  failed=$((failed + 1))
  echo "FAIL: output repeats a denylisted term"
fi
branch message
commit notes.txt 'fine text' 'notes: from quuxington'
expect 1 'HIT denylist .* message: notes: from <denylist:3>' 'term in message' anon
branch name
commit data/zorblax-list.txt 'fine text' 'data: list'
expect 1 'HIT denylist .* file name: data/<denylist:2>-list.txt' 'term in file name' anon

# allowlist: excuses exactly the span it matches, nothing around it
branch allowed
commit notes.txt "write to $DEMO" 'notes: demo'
expect 0 'anon_check: clean' 'allowlisted line passes' anon
commit notes.txt "$DEMO and zorblax" 'notes: both'
expect 1 'HIT denylist' 'allowlist does not hide the rest of a line' anon
branch allowed
commit notes.txt "write to x$DEMO" 'notes: longer address'
expect 1 'HIT email' 'allowlist entry excuses only its exact span' anon
branch allowed
commit notes.txt "write to zorblax@""corp.example.org" 'notes: term as local part'
printf 're:[a-z]+@corp\\.example\\.org\n' >>scripts/anon_allow.txt
expect 1 'HIT denylist' 'regex entry around a term does not hide it' anon
for bad in 're:.*' 're:x?' 're:zorb.*' 'ZorBlax' 're:q[u]+xington'; do
  git checkout -q -- scripts/anon_allow.txt
  printf '%s\n' "$bad" >>scripts/anon_allow.txt
  expect 2 'empty string|matches denylist term' "allowlist entry refused: $bad" anon
done
git checkout -q -- scripts/anon_allow.txt
printf 're:.*\n' >>scripts/anon_allow.txt
expect 2 'empty string' 'empty-matching entry refused without a denylist too' anon --no-denylist
git checkout -q -- scripts/anon_allow.txt
branch allowed
commit notes.txt "to bob@""corp.example.org" 'notes: wider entry'
printf 're:to [a-z]+@corp\\.example\\.org\n' >>scripts/anon_allow.txt
expect 1 'HIT email' 'entry wider than the hit does not excuse it' anon
git checkout -q -- scripts/anon_allow.txt

# lockfile integrity hashes: a term inside the random base64 is not a hit
branch lockfile
h="sha512-AbCdEfGh0123zorblaxIjKlMnOp4567QrStUvWx89=="
commit ui/package-lock.json "      \"integrity\": \"$h\"," 'ui: lockfile'
expect 0 'anon_check: clean' 'term inside an integrity hash' anon
commit ui/package-lock.json "      \"resolved\": \"zorblax\"," 'ui: lockfile'
expect 1 'HIT denylist' 'term outside the hash still hits' anon

# annotated tags pointing into the range: message and tagger are scanned
branch tagged
commit notes.txt 'plain' 'notes: tagged'
git tag -a v9 -m 'release for quuxington'
expect 1 'HIT denylist .* tag v9 message' 'annotated tag message' anon
git tag -d v9 >/dev/null

# pattern scans: home path, temp path, secret, email, session id
branch patterns
commit notes.txt "data in /Us""ers/alice/data" 'notes: path'
expect 1 'HIT home-path' 'home path' anon
branch patterns
commit notes.txt "log at /private/tmp/clau""de-501/x" 'notes: tmp'
expect 1 'HIT temp-path' 'temp path' anon
branch patterns
commit notes.txt "key gh""p_abcdefghijklmnopqrstuvwxyz0123456789" 'notes: key'
expect 1 'HIT secret ' 'fake token' anon
branch patterns
commit notes.txt "api_""key = 'abcd1234efgh5678'" 'notes: key'
expect 1 'HIT secret-assign' 'key assignment' anon
branch patterns
commit notes.txt "mail bob@""corp.example.org" 'notes: mail'
expect 1 'HIT email' 'email address' anon
branch patterns
commit notes.txt "session 1b2c3d4e-0000-4abc-8def-""0123456789ab" 'notes: sid'
expect 1 'HIT session-id' 'session id' anon
branch fileurl
commit notes.txt "open file:///Us""ers/alice/notes.pdf" 'notes: file url'
expect 1 'HIT home-path' 'home path in a file:// URL' anon

# a multi-word term split by a line wrap
branch wrapped
commit notes.txt "$(printf 'we met the Blue Heron\n  farm people')" 'notes: wrapped'
expect 1 'HIT denylist .*<denylist:4>' 'multi-word term across a line wrap' anon
branch wrapped
commit notes.txt "$(printf 'intro\nfarm people')" 'notes: two lines'
commit notes.txt "$(printf 'we met the Blue Heron\nfarm people')" 'notes: intro'
expect 1 'HIT denylist .*<denylist:4>' 'wrapped term into an unchanged line' anon
branch wrapped
commit notes.txt "$(printf 'the Blue Heron\nfarm\n\n\nend')" 'notes: published'
git update-ref refs/remotes/origin/ctx HEAD
commit notes.txt "$(printf 'the Blue Heron\nfarm\nnew line\n\nend')" 'notes: next'
expect 0 'anon_check: clean' 'wrapped term in unchanged lines only' anon
git update-ref -d refs/remotes/origin/ctx
for pre in '# ' '> ' '// ' '% ' ' * ' '- '; do
  branch wrapped
  commit notes.txt "$(printf '%sthe Blue Heron\n%sfarm people' "$pre" "$pre")" 'notes: prefixed'
  expect 1 'HIT denylist .*<denylist:4>' "wrapped term behind line prefix '$pre'" anon
done

# files git would call binary: -diff and NUL bytes are scanned or fail
branch binary
put .gitattributes '*.txt -diff'
commit notes.txt 'we used zorblax' 'notes: -diff file'
expect 1 'HIT denylist .* notes.txt:1' 'term in a -diff file' anon
branch binary
mkdir -p data/sub
printf 'head\000tail\n' >data/blob.bin
git add -A
git commit -qm 'data: blob'
expect 1 'HIT binary .* data/blob.bin' 'file with a NUL byte fails' anon
printf 'binary:data/*.bin\n' >>scripts/anon_allow.txt
expect 0 'NOTE binary not scanned \(allowlisted\)' 'binary glob in the allowlist' anon
for bad in 'binary:*.bin' 'binary:*/blob.bin' 'binary:d?ta/blob.bin' 'binary:data/'; do
  git checkout -q -- scripts/anon_allow.txt
  printf '%s\n' "$bad" >>scripts/anon_allow.txt
  expect 2 'binary glob must be <dir>/<glob>' "binary glob refused: $bad" anon
done
git checkout -q -- scripts/anon_allow.txt
printf 'head\000tail\n' >data/sub/blob.bin
git add -A
git commit -qm 'data: nested blob'
printf 'binary:data/*\n' >>scripts/anon_allow.txt
expect 1 'HIT binary .* data/sub/blob.bin' 'binary glob does not reach into subfolders' anon
git checkout -q -- scripts/anon_allow.txt

# the gate reads the allowlist from the tip, not from the working tree
branch allowtip
commit notes.txt "mail eve@""corp.example.org" 'notes: mail'
printf '%s\n' "eve@""corp.example.org" >>scripts/anon_allow.txt
expect 0 'allowlist from working tree' 'anon alone uses the working tree' anon
expect nz 'allowlist from [0-9a-f]+:scripts/anon_allow.txt' 'gate ignores an uncommitted entry' gate
git checkout -q -- scripts/anon_allow.txt

# author and committer must match origin/main's tip
branch author
put notes.txt 'plain'
GIT_AUTHOR_NAME=someone git commit -qm 'notes: other author'
expect 1 'HIT author' 'wrong author' anon
branch committer
put notes.txt 'plain'
GIT_COMMITTER_NAME=someone git commit -qm 'notes: other committer'
expect 1 'HIT author' 'wrong committer' anon

# denylist missing or empty: hard fail; --no-denylist runs the patterns loudly
git checkout -q clean
mv docs/private/denylist.txt "$T/dl.txt"
expect 2 'denylist .* missing' 'missing denylist fails' anon
expect nz 'FAIL anon check' 'gate fails without denylist' gate
expect 0 'WITHOUT denylist' 'no-denylist flag on a clean range' anon --no-denylist
git checkout -q patterns
expect 1 'HIT session-id' 'no-denylist still runs the patterns' anon --no-denylist
git checkout -q clean
printf '# comments only\n\n' >docs/private/denylist.txt
expect 2 'no terms' 'empty denylist fails' anon
expect 0 "denylist $T/dl.txt" 'ANON_DENYLIST override' env ANON_DENYLIST="$T/dl.txt" \
  bash scripts/anon_check.sh
mv "$T/dl.txt" docs/private/denylist.txt

# --all scans history that the default range skips
branch pushed
commit notes.txt 'zorblax once' 'notes: old'
git update-ref refs/remotes/origin/pushed HEAD
expect 0 'anon_check: 0 commits' 'default range skips pushed commits' anon
# the default range uses local tracking refs: one warning line says so; an
# explicit range prints none
expect 0 'uses local tracking refs: git fetch first or give a range' 'default range warns' anon
out="$(anon origin/main..HEAD 2>&1 || true)" # this branch holds a hit: exit 1 is fine
if grep -q 'tracking refs' <<<"$out"; then
  failed=$((failed + 1))
  echo "FAIL: explicit range prints the default-range warning"
fi
expect 1 'HIT denylist' '--all scans all history' anon --all
git update-ref -d refs/remotes/origin/pushed

# version rule
branch version
commit adapters/plugin/README.md 'readme' 'plugin: readme'
expect 1 'FAIL adapters/plugin changed .* version 0.1.0' 'plugin change without bump' gate
bump 0.1.1
git commit -qm 'plugin: 0.1.1'
expect 0 'release_check: PASS' 'plugin change with bump' gate

# R10: plugin.json of research-kit equals src/research_kit/VERSION; a change
# under src/research_kit/ counts as a change of the plugin
branch vmis
put adapters/plugin/.claude-plugin/plugin.json '{"name": "research-kit", "version": "0.1.1"}'
git commit -qm 'plugin: 0.1.1, VERSION left'
expect 1 'FAIL .*plugin.json has version 0.1.1 but src/research_kit/VERSION has 0.1.0' 'plugin.json bumped alone' gate
branch vmis2
commit src/research_kit/VERSION '0.1.1' 'core: VERSION 0.1.1, plugin.json left'
expect 1 'FAIL .*plugin.json has version 0.1.0 but src/research_kit/VERSION has 0.1.1' 'VERSION bumped alone' gate
branch novers
git rm -q src/research_kit/VERSION
git commit -qm 'core: no VERSION'
expect 1 'FAIL .*src/research_kit/VERSION is missing or empty' 'a missing VERSION file' gate
branch emptyvers
put src/research_kit/VERSION ''
git commit -qm 'core: empty VERSION'
expect 1 'FAIL .*src/research_kit/VERSION is missing or empty' 'an empty VERSION file' gate
# 0.3.3 W1: the Codex manifest copies VERSION too
branch cxok
bump 0.1.1
put adapters/plugin/.codex-plugin/plugin.json '{"name": "research-kit", "version": "0.1.1"}'
git commit -qm 'plugin: codex manifest 0.1.1'
expect 0 'release_check: version ok' 'codex plugin.json equal to VERSION passes' gate
branch cxmis
bump 0.1.1
put adapters/plugin/.codex-plugin/plugin.json '{"name": "research-kit", "version": "0.1.0"}'
git commit -qm 'plugin: codex manifest 0.1.0, VERSION 0.1.1'
expect 1 'FAIL adapters/plugin/.codex-plugin/plugin.json has version 0.1.0 but src/research_kit/VERSION has 0.1.1' 'codex plugin.json differing from VERSION fails' gate
# 0.3.5 W1: the root manifest (Vibe, and Codex's hooks pointer) copies VERSION too
branch rootok
bump 0.1.1
put adapters/plugin/plugin.json '{"name": "research-kit", "version": "0.1.1"}'
git commit -qm 'plugin: root manifest 0.1.1'
expect 0 'release_check: version ok' 'root plugin.json equal to VERSION passes' gate
branch rootmis
bump 0.1.1
put adapters/plugin/plugin.json '{"name": "research-kit", "version": "0.1.0"}'
git commit -qm 'plugin: root manifest 0.1.0, VERSION 0.1.1'
expect 1 'FAIL adapters/plugin/plugin.json has version 0.1.0 but src/research_kit/VERSION has 0.1.1' 'root plugin.json differing from VERSION fails' gate
# 0.3.2 W9: with an rk core at the tip the gate runs the plain-shell proof
# (plainshell.py scenario, scan, size) on the export; a stub stands in for it here
PSDIR=src/research_kit/scripts
ps_stub() { # <exit of scenario> <exit of scan> [<exit of size>]: a plainshell.py that says so
  printf '%s\n' 'import sys' "rc = {'scenario': $1, 'scan': $2, 'size': ${3:-0}}[sys.argv[1]]" \
    "print('plain-shell ' + sys.argv[1] + (': template/AGENTS.md:4: SendMessage' if rc else ': ok'))" \
    'sys.exit(rc)'
}
branch coreonly
put "scripts/plainshell.py" "$(ps_stub 0 0)"
commit src/research_kit/scripts/rk.py '# core' 'core: change, no bump'
expect 1 'FAIL adapters/plugin changed .* version 0.1.0' 'core-only change without bump' gate
bump 0.1.1
git commit -qm 'core: 0.1.1'
expect 0 'release_check: PASS' 'core-only change with bump' gate
expect 0 'release_check: plain-shell scenario: ok' 'rk core at the tip: the plain-shell scenario runs' fgate
expect 0 'release_check: plain-shell scan: ok' 'rk core at the tip: the plain-shell scan runs' fgate
expect 0 'release_check: plain-shell size: ok' 'rk core at the tip: the size check per setup runs' fgate
for ps in '1 0:scenario' '0 1:scan' '0 0 1:size'; do
  branch "ps-${ps#*:}"
  bump 0.1.1
  put "$PSDIR/rk.py" '# core'
  commit "scripts/plainshell.py" "$(ps_stub ${ps%:*})" "core: plain-shell ${ps#*:} fails"
  expect 1 "FAIL plain-shell ${ps#*:} \\(above\\)" "a failing plain-shell ${ps#*:} fails the gate" gate
  expect 1 "release_check: plain-shell ${ps#*:}: template/AGENTS.md:4: SendMessage" \
    "the gate shows what the plain-shell ${ps#*:} found" gate
done
branch ps-export # the proof runs on the tip's export, not the working tree
bump 0.1.1
put "$PSDIR/rk.py" '# core'
commit "scripts/plainshell.py" "$(ps_stub 0 0)" 'core: plain-shell proof passes'
printf '%s\n' "$(ps_stub 1 1)" >"scripts/plainshell.py"
expect 0 'release_check: plain-shell scan: ok' 'a dirty working tree does not change the proof' fgate
git checkout -q -- "scripts/plainshell.py"
branch pyproj # the root pyproject.toml defines the installed package
commit pyproject.toml '[project]' 'package: pyproject, no bump'
expect 1 'FAIL adapters/plugin changed .* version 0.1.0' 'pyproject change without bump' gate
bump 0.1.1
git commit -qm 'package: 0.1.1'
expect 0 'release_check: PASS' 'pyproject change with bump' gate
branch pysuite # the gate runs the tests under tests/
bump 0.1.1
commit tests/test_fail.py 'import sys; sys.exit(1)' 'tests: failing suite'
expect 1 'FAIL suite tests/test_fail.py' 'a failing suite under tests is run' gate
branch shsuite # and those in its folders
bump 0.1.1
commit tests/hooks/test-fail.sh 'exit 1' 'tests: failing suite of the hooks'
expect 1 'FAIL suite tests/hooks/test-fail.sh' 'a failing suite in a folder of tests is run' gate
# a suite outside tests/ would never run: the gate fails (0.3.2 B2; D-718: beside the
# code too)
for f in tools/test-x.sh guide/test_x.py test-top.sh scripts/test-x.sh \
  src/research_kit/scripts/test_x.py adapters/plugin/hooks/test-x.sh; do
  branch lostsuite
  bump 0.1.1
  commit "$f" 'exit 0' 'a suite outside'
  expect 1 "^$f\$" "a suite at $f is named" gate
  expect 1 'FAIL a test suite lies outside tests/' "a suite at $f fails the gate" gate
done
# m8: an adapter whose plugin.json origin/main lacks (the 0.3.2 move) skips the bump
# rule, and the gate log says so
branch newadapter
commit adapters/other/.claude-plugin/plugin.json '{"name": "other", "version": "0.1.0"}' 'adapter: new'
expect 0 'adapters/other/.claude-plugin/plugin.json has no version on origin/main \(new path\), version bump rule skipped' \
  'a new adapter path skips the bump rule' gate

# DB-223: suites run side by side (RK_GATE_JOBS, by default the CPU count, at most 6;
# 1 = one after another). A failing suite fails the gate with its whole output as one
# block and ends the suites still running, with their processes. RDV is a folder the
# test suites share; one pass only (no system python), so each suite runs once.
pgate() { # pgate <rdv> [VAR=value...]: the gate on this branch
  mkdir -p "$1"
  env RDV="$1" RK_SYSTEM_PYTHON="$T/none" "${@:2}" bash scripts/release_check.sh
}
branch parallel
meet() { # a suite that passes only while suite <other> runs at the same time: it waits a
  # minute for it, or MEET tenths of a second where the other is not to come
  printf 'touch "$RDV/%s"; i=0\nuntil [ -f "$RDV/%s" ]; do\n  i=$((i + 1)); [ $i -lt ${MEET:-600} ] || exit 1; sleep 0.1\ndone\n' "$1" "$2"
}
put tests/test-meet-a.sh "$(meet a b)"
commit tests/test-meet-b.sh "$(meet b a)" 'scripts: two suites that meet'
expect 0 'suite ok tests/test-meet-b\.sh [0-9]+ s$' 'RK_GATE_JOBS=2: two suites side by side' \
  pgate "$T/rdv1" RK_GATE_JOBS=2
if [ "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)" -gt 1 ]; then
  expect 0 'suite ok tests/test-meet-a\.sh' 'by default suites run side by side' pgate "$T/rdv2"
fi
expect 1 'FAIL suite tests/test-meet-a\.sh' 'RK_GATE_JOBS=1: one after another' \
  pgate "$T/rdv3" RK_GATE_JOBS=1 MEET=50
expect 1 'RK_GATE_JOBS=0: give a whole number' 'RK_GATE_JOBS=0 is refused' pgate "$T/rdv4" RK_GATE_JOBS=0
expect 1 'RK_GATE_JOBS=x: give a whole number' 'RK_GATE_JOBS=x is refused' pgate "$T/rdv4" RK_GATE_JOBS=x
# K1 (crit12): a leading zero made bash read the count as octal: 08 discarded the whole
# suite loop and the gate passed with no suite run (and stamped); 00 hung. Both refused.
capped() { # capped <secs> <cmd...>: the command's output and exit; killed after secs (exit 143)
  local f="$T/capped.out" p w rc=0
  "${@:2}" >"$f" 2>&1 &
  p=$!
  (sleep "$1"; kill "$p") >/dev/null 2>&1 &
  w=$!
  wait "$p" || rc=$?
  kill "$w" 2>/dev/null || true
  cat "$f"
  return "$rc"
}
expect 1 'RK_GATE_JOBS=08: give a whole number' 'RK_GATE_JOBS=08 is refused' \
  capped 120 pgate "$T/rdv4" RK_GATE_JOBS=08
expect 1 'RK_GATE_JOBS=00: give a whole number' 'RK_GATE_JOBS=00 is refused, no hang' \
  capped 120 pgate "$T/rdv4" RK_GATE_JOBS=00
expect 1 'RK_GATE_JOBS=018: give a whole number' 'RK_GATE_JOBS=018 is refused' \
  capped 120 pgate "$T/rdv4" RK_GATE_JOBS=018
# a silent abort of the suite loop is a FAIL, never a PASS: a copy of the gate whose pool
# call has an octal error (the same silent discard) must fail on the suite count
mkdir "$T/mut"
cp "$S/anon_check.sh" "$S/anon_check.py" "$T/mut/"
sed 's/reap \$((jobs - 1))/reap $((jobs - 08))/' "$S/release_check.sh" >"$T/mut/release_check.sh"
grep -q 'jobs - 08' "$T/mut/release_check.sh" || { failed=$((failed + 1)); echo "FAIL: mutated gate copy not made"; }
expect 1 'FAIL suite count: 0 ok, [0-9]+ started, 2 expected' 'a suite loop cut short fails the gate' \
  env RDV="$T/rdv4" RK_SYSTEM_PYTHON="$T/none" RK_GATE_JOBS=2 bash "$T/mut/release_check.sh"
branch parfail
put tests/test-a-slow.sh 'sleep 60 & echo $! >"$RDV/slow.pid"; wait $! && : >"$RDV/slow.ended"'
put tests/test-b-fail.sh 'for i in $(seq -w 1 30); do echo "b-line-$i"; done; exit 1'
commit tests/test-c-chatty.sh 'for i in $(seq 1 30); do echo c-line; sleep 0.1; done' \
  'scripts: a slow, a failing and a chatty suite'
parfail() { # the gate's exit, its b-/c- lines on one line, the slow suite's sleep, its end
  local o rc=0 p
  o="$(pgate "$1" RK_GATE_JOBS=3 2>&1)" || rc=$?
  printf '%s\n' "$o"
  echo "rc: $rc"
  echo "lines: $(printf '%s\n' "$o" | grep -E '^[bc]-line' | tr '\n' ' ')"
  p="$(cat "$1/slow.pid" 2>/dev/null || echo none)"
  if kill -0 "$p" 2>/dev/null; then echo "slow: running"; kill "$p"; else echo "slow: gone"; fi
  if [ -e "$1/slow.ended" ]; then echo "waited: yes"; else echo "waited: no"; fi
}
pf="$(parfail "$T/rdv5")"
expect 0 '^rc: 1$' 'a failing suite among others fails the gate' printf '%s\n' "$pf"
expect 0 'FAIL suite tests/test-b-fail\.sh' 'the FAIL line names the failing suite' printf '%s\n' "$pf"
expect 0 "^lines: $(seq -w 1 30 | sed 's/^/b-line-/' | tr '\n' ' ')\$" \
  'a failing suite: its whole output, one block, no other suite in it' printf '%s\n' "$pf"
expect 0 '^slow: gone$' 'a failure ends the running suites with their processes' printf '%s\n' "$pf"
expect 0 '^waited: no$' 'a failure does not wait for the running suites' printf '%s\n' "$pf"

# R19: the AGENTS.md template is at most 24,576 bytes
tplsize() { # <bytes>: a template file of exactly that size, new stamp
  local s='<!-- research-kit: 2026-01-03a -->'
  { printf '%s\n' "$s"; head -c "$(($1 - ${#s} - 1))" /dev/zero | tr '\0' x; } >"$TPL/AGENTS.md"
  git add -A
  git commit -qm "template: $1 bytes"
}
branch size
bump 0.1.1
tplsize 24576
expect 0 'release_check: size ok' 'template of 24576 bytes passes' gate
tplsize 24577
expect 1 'FAIL .*AGENTS.md is 24577 bytes, over 24576' 'template of 24577 bytes fails' gate
branch notpl
bump 0.1.1
git rm -q "$TPL/AGENTS.md"
git commit -qm 'template: gone'
expect 1 'FAIL .*AGENTS.md is missing or empty' 'a missing template fails the size step' gate

# R2: the plugin holds no core file and no text names one by path
corepath() { # <file> <text> <name>
  branch corepath
  bump 0.1.1
  commit "$1" "$2" 'a core path'
  expect 1 "^$1:1:" "core path in $3" gate
}
corepath adapters/plugin/hooks/guard-delete.sh 'python3 -I "$P/scripts/rk.py" list' 'a hook'
corepath adapters/plugin/hooks/hooks.json '"command": "python3 scripts/ledger/search/lookup.py"' 'hooks.json'
corepath adapters/plugin/hooks/codex-hooks.json '"command": "python3 scripts/ledger/search/lookup.py"' 'codex-hooks.json'
corepath adapters/plugin/skills/rk-doctor/SKILL.md 'run rk.py doctor' 'a skill the user starts'
corepath adapters/plugin/skills/team/SKILL.md 'python3 -I ".../rk.py" list' 'a skill'
corepath "$TPL/kinds/paper.md" 'run skills/research-kit/scripts/ledger/search/lookup.py' 'the template'
corepath README.md 'run rk.py' 'the README'
corepath guide/install.md 'run rk.py' 'a guide page'
corepath adapters/plugin/hooks/loader.py 'return _core() / "lookup.py"' 'a by-path loader'
# 0.3.2: the hook module and session.py are core modules too
corepath adapters/plugin/hooks/rk-hook.sh 'python3 "$C/hook.py" pre-tool' 'the launcher'
corepath adapters/plugin/hooks/rk-hook.sh 'python3 "$C/hook/main.py" pre-tool' 'the launcher, a file of hook/'
corepath guide/install.md 'see session.py' 'a guide page naming session.py'
corepath src/research_kit/guides/waste.md 'run python3 rk.py' 'a packaged guide (W5)'
corepath adapters/plugin/skills/research-kit/SKILL.md 'see ${CLAUDE_PLUGIN_ROOT}/skills/research-kit/template/' 'a core folder'
# test files feed such names to the code under test as data: tests/ is not scanned (D-302)
for f in tests/hooks/test-guard-delete.sh tests/hooks/test_x.py \
  tests/hooks/test-guard-server.py tests/scenarios/runner.py; do
  branch corepath
  bump 0.1.1
  commit "$f" '# python3 -I "$P/scripts/rk.py" list' 'a test file'
  expect 0 'release_check: PASS' "a core path in $f is no hit" gate
done
branch corepath
bump 0.1.1
commit adapters/plugin/skills/research-kit/scripts/rk.py '# a copy' 'a core copy'
expect 1 'FAIL adapters/plugin holds core files' 'a core file inside the plugin' gate
branch corepath
bump 0.1.1
commit README.md 'a framework.py and a rk-py-like word' 'look-alike'
expect 0 'release_check: PASS' 'a word that only ends in rk.py is no hit' gate

# stamp rule (version bumped, so only the stamp rule can fail)
branch stamp
bump 0.1.1
put "$TPL/AGENTS.md" '<!-- research-kit: 2026-01-01a -->'
printf 'rule one, changed\n' >>"$TPL/AGENTS.md"
git add -A
git commit -qm 'template: rule one'
expect 1 'FAIL .*AGENTS.md changed but its stamp' 'template change without stamp' gate
put "$TPL/AGENTS.md" '<!-- research-kit: 2026-01-02a -->'
printf 'rule one, changed\n' >>"$TPL/AGENTS.md"
git add -A
git commit -qm 'template: stamp'
expect 0 'release_check: PASS' 'template change with stamp' gate

# default range: what a push to the upstream sends, also commits that another
# remote branch already holds
branch held
bump 0.1.1
put "$TPL/AGENTS.md" '<!-- research-kit: 2026-01-01a -->'
printf 'rule one, held\n' >>"$TPL/AGENTS.md"
git add -A
git commit -qm 'template: held'
git update-ref refs/remotes/origin/other HEAD
expect 1 'FAIL .*AGENTS.md changed but its stamp' 'default range keeps commits another remote branch holds' gate
git update-ref -d refs/remotes/origin/other
git branch -q upbase HEAD
git config branch.held.remote .
git config branch.held.merge refs/heads/upbase
expect 0 'no commits in range \(refs/heads/upbase\.\.HEAD\)' 'default range starts at the upstream' gate
git config --remove-section branch.held

# D-693: a release is a merge commit from dev on main plus a tag. Once, dev takes
# main in (-s ours: no file changes); from then on the range of a release is
# origin/main..<merge commit>, and it holds merge commits
RB0="$(git rev-parse origin/main)"
git checkout -q --orphan devrel origin/main # a dev with a history of its own
git commit -qm 'dev: release state'
bump 0.1.1
commit notes.txt 'dev work' 'dev: work'
T0="$(git rev-parse 'HEAD^{tree}')"
git checkout -q -B unlinked devrel # before the link the range has no boundary
printf 'rule one, unlinked\n' >>"$TPL/AGENTS.md"
git commit -qam 'template: no new stamp'
expect 1 'FAIL .*AGENTS.md changed but its stamp' 'no common history: the stamp rule compares with origin/main' gate
git checkout -q devrel
git merge -q --allow-unrelated-histories -s ours origin/main -m 'dev: link main and dev'
expect 0 "^$T0\$" 'linking main and dev changes no file' git rev-parse 'HEAD^{tree}'
expect 0 'release_check: 3 commits \(origin/main\.\.HEAD\)' 'dev: the default range is origin/main..HEAD' gate
expect 0 'release_check: PASS' 'the linking merge itself passes as a release' gate
mrel() { # the release merge of branch <src> on origin/main, checked out as relmain
  git checkout -q -B relmain origin/main
  git merge -q --no-ff "$1" -m 'research-kit release'
}
mrel devrel
expect 0 'release_check: 4 commits \(origin/main\.\.HEAD\)' 'release merge: the range holds dev and the merge' gate
expect 0 'release_check: PASS' 'release merge: passes' gate
expect 0 "^$T0\$" 'release merge: main has the tree of dev' git rev-parse 'HEAD^{tree}'
git checkout -q devrel
git merge -q --ff-only relmain
expect 0 '^0[[:space:]]+0$' 'dev moved to the release merge: 0 ahead, 0 behind' \
  git rev-list --left-right --count relmain...devrel
git checkout -q -B allhist devrel
commit old.txt 'an old line with zorblax' 'dev: old'
git update-ref refs/remotes/origin/allhist HEAD
expect 1 'HIT denylist .* old.txt' '--all scans all history' gate --all
expect 1 'FAIL --all' '--all takes no range' gate --all origin/main..HEAD
git config branch.allhist.remote .
git config branch.allhist.merge refs/remotes/origin/allhist
expect 0 'no commits in range \(refs/remotes/origin/allhist\.\.HEAD\)' 'an upstream wins over origin/main' gate
git config --remove-section branch.allhist
git update-ref -d refs/remotes/origin/allhist
# the rules over a merged range
branch mver
commit adapters/plugin/README.md 'readme' 'plugin: readme, no bump'
mrel mver
expect 1 'FAIL adapters/plugin changed .* version 0.1.0' 'release merge: the version rule' gate
branch mstamp
bump 0.1.1
commit "$TPL/AGENTS.md" '<!-- research-kit: 2026-01-01a -->' 'template: no new stamp'
mrel mstamp
expect 1 'FAIL .*AGENTS.md changed but its stamp' 'release merge: the stamp rule' gate
branch mgone # a dev commit goes public with the merge, also what a later one removed
commit notes.txt 'zorblax for a while' 'notes: term'
commit notes.txt 'plain again' 'notes: term gone'
mrel mgone
expect 1 'HIT denylist .* notes.txt' 'release merge: a term a later dev commit removed' gate
branch mevil
commit notes.txt 'plain' 'notes: plain'
git checkout -q -B relmain origin/main
git merge -q --no-ff --no-commit mevil >/dev/null 2>&1
put notes.txt 'zorblax'
git commit -qm 'research-kit release'
expect 1 'HIT denylist .* notes.txt' 'release merge: a term the merge itself adds' anon origin/main..HEAD
# a branch cut before the last release, landed after it: the range also builds on
# that old commit, whose stamp is the released one; only the release counts
branch mlate
bump 0.1.1
commit "$TPL/AGENTS.md" '<!-- research-kit: 2026-01-02a -->' 'template: stamped'
git branch -q -f late
printf 'rule two\n' >>"$TPL/AGENTS.md" # same stamp, same release: allowed
git commit -qam 'template: rule two'
mrel mlate
git update-ref refs/remotes/origin/main HEAD
git checkout -q mlate
git merge -q --ff-only relmain
git checkout -q late
commit late.txt 'late work' 'late: work'
git checkout -q mlate
git merge -q --no-ff late -m 'land late'
mrel mlate
expect 0 'release_check: stamps ok' 'release merge: a late branch does not fail the stamp rule' gate
git update-ref refs/remotes/origin/main "$RB0"

# DB-217: a PASS writes a stamp under the git common dir, named by a key over
# every input that decides the result; --reuse (the pre-push hook) skips a run
# whose stamp exists, RK_GATE_FULL=1 runs it in full; a FAIL, a dirty working
# tree, a working tree that is not the tip's or a run that skipped a check
# writes none. Each suite prints its duration.
lacks() { # lacks <ERE> <cmd...>: the command's output and exit; 9 if a line matches
  local o rc=0
  o="$("${@:2}" 2>&1)" || rc=$?
  printf '%s\n' "$o"
  if grep -qE -- "$1" <<<"$o"; then return 9; fi
  return "$rc"
}
nstamps() { { ls "$R/.git/rk-gate" 2>/dev/null || true; } | { grep -vc '^suites-' || true; }; }
reused() { lacks 'version ok' gate --reuse "$@"; } # a reused run checks nothing
full() { lacks 'PASS reused' gate --reuse "$@"; }  # --reuse, but no stamp matches
branch reuse
bump 0.1.1
git commit -qm 'plugin: 0.1.1'
commit tests/test-quick.sh 'true' 'scripts: a quick suite'
RB="$(git rev-parse origin/main)" # the range's base, kept while origin/main moves
n0="$(nstamps)"
expect 0 'release_check: PASS, stamp [0-9a-f]{12} written' 'a PASS writes a stamp' gate "$RB..HEAD"
expect 0 "^$((n0 + 1))\$" 'the stamp is a file under the git common dir' nstamps
expect 0 'release_check: suite ok tests/test-quick\.sh [0-9]+ s$' 'each suite prints its duration' \
  fgate "$RB..HEAD"
expect 0 'PASS reused: stamp [0-9a-f]{12} written 20' '--reuse skips a run whose stamp exists' \
  reused "$RB..HEAD"
expect 0 'PASS reused' '--reuse: the same range spelled with a ref' reused origin/main..HEAD
expect 0 'version ok' 'RK_GATE_FULL=1 runs in full' lacks 'PASS reused' \
  env RK_GATE_FULL=1 bash scripts/release_check.sh --reuse "$RB..HEAD"
# the key: the range's commits with its base and tip, origin/main, the annotated
# tags into the range, the denylist and the gate scripts
expect 0 'version ok' 'another base: no reuse' full HEAD~1..HEAD
printf '# changed\n' >>scripts/anon_check.py
expect 0 'version ok' 'a changed gate script: no reuse' full "$RB..HEAD"
git checkout -q -- scripts/anon_check.py
cp docs/private/denylist.txt "$T/dl.bak"
printf 'grimwold\n' >>docs/private/denylist.txt
expect 0 'version ok' 'a changed denylist: no reuse' full "$RB..HEAD"
mv "$T/dl.bak" docs/private/denylist.txt
git update-ref refs/remotes/origin/main "$(git commit-tree "$RB^{tree}" -p "$RB" -m 'base again')"
expect 0 'version ok' 'origin/main moved: no reuse' full "$RB..HEAD"
git update-ref refs/remotes/origin/main "$RB"
git tag -a rtag -m 'release' HEAD
expect 0 'version ok' 'an annotated tag into the range: no reuse' full "$RB..HEAD"
git tag -d rtag >/dev/null
expect 0 'PASS reused' 'the stamp holds again once the tag is gone' reused "$RB..HEAD"
# a linked worktree shares the git common dir, so its stamps
git worktree add -q --detach "$T/wt2" reuse
expect 0 'PASS reused' 'a linked worktree finds the stamp' \
  bash -c 'cd "$1" && bash scripts/release_check.sh --reuse "$2..HEAD"' _ "$T/wt2" "$RB"
# no stamp: a tip whose tree is not the working tree's, a dirty tree, a skipped check, a FAIL
expect 0 'PASS \(no stamp: the working tree is not the tip.s tree\)' 'other tree: no stamp' \
  gate "$RB..HEAD~1"
expect 0 'version ok' 'other tree: --reuse runs in full' full "$RB..HEAD~1"
branch nostamp
bump 0.1.1
git commit -qm 'plugin: 0.1.1, no stamp'
n0="$(nstamps)"
put notes.txt 'staged, not committed'
expect 0 'PASS \(no stamp: the working tree has changes\)' 'dirty tree: no stamp' gate
git reset -q --hard
printf 'unstaged\n' >>notes.txt
expect 0 'PASS \(no stamp: the working tree has changes\)' 'unstaged change: no stamp' gate
git checkout -q -- notes.txt
expect 0 'PASS \(no stamp: .*system pass skipped' 'skipped system pass: no stamp' \
  env RK_SYSTEM_PYTHON="$T/none" bash scripts/release_check.sh
mv "$R/.git/rk-gate" "$T/rk-gate.bak"
: >"$R/.git/rk-gate" # a file where the stamp folder goes: the write fails
expect 0 'PASS \(WARNING no stamp: cannot write' 'a stamp that cannot be written: PASS, warned' gate
rm -f "$R/.git/rk-gate"
mv "$T/rk-gate.bak" "$R/.git/rk-gate"
expect 0 "^$n0\$" 'no stamp written by these runs' nstamps
expect 0 'version ok' 'none of them stamped: --reuse runs in full' full
branch failstamp
commit adapters/plugin/README.md 'readme' 'plugin: readme, no bump'
n0="$(nstamps)"
expect 1 'FAIL adapters/plugin changed' 'a FAIL' gate
expect 0 "^$n0\$" 'a FAIL writes no stamp' nstamps
expect 1 'FAIL adapters/plugin changed' '--reuse after a FAIL runs again' gate --reuse

# T-622: ruff and pyrefly (5a), the stand-ins of the top of this file
branch lint
bump 0.1.1
git commit -qm 'plugin: 0.1.1, lint'
expect 0 'release_check: ruff ok' 'lint: a clean tip passes ruff' gate --rules
expect 0 'release_check: pyrefly ok' 'lint: a clean tip passes pyrefly' gate --rules
n0="$(nstamps)"
for t in RUFF:ruff PYREFLY:pyrefly; do
  expect 0 "WARNING ${t#*:} not found, ${t#*:} check SKIPPED" "lint: a missing ${t#*:} is said" \
    env "RK_${t%:*}=$T/none" bash scripts/release_check.sh
  expect 0 "PASS \\(no stamp: ${t#*:} skipped\\)" "lint: a missing ${t#*:} passes without a stamp" \
    env "RK_${t%:*}=$T/none" bash scripts/release_check.sh
done
for t in RUFF:ruff PYREFLY:pyrefly; do
  expect 1 "FAIL ${t#*:} check: .* does not answer as ${t#*:}" "lint: another program under the name of ${t#*:} is refused" \
    env "RK_${t%:*}=$(command -v true)" bash scripts/release_check.sh
done
expect 0 "^$n0\$" 'lint: a skipped tool writes no stamp' nstamps
expect 0 'PASS, stamp [0-9a-f]{12} written' 'lint: with both tools the run stamps' gate
for t in ruff pyrefly; do
  branch "lint-$t"
  commit "finding-$t" 'x' "lint: a $t finding"
  expect 1 "FAIL $t check" "lint: a $t finding is refused by --rules" gate --rules
  expect 1 "^$t: a finding\$" "lint: the full gate shows what $t found" gate
done

# T-959: the order of the code folders (5b): persistence uses reports, above it
branch layers
cp "$S/layers.py" scripts/
L=src/research_kit/scripts/ledger
put $L/reports/views.py 'X = 1'
put $L/persistence/planted.py 'from research_kit.scripts.ledger.reports import views'
git commit -qm 'layers: persistence uses reports'
expect 1 '^src/research_kit/scripts/ledger/persistence/planted\.py:1 uses ledger/reports/views$' \
  'layers: a use upwards fails and is named' gate --rules

# the system tools are in the key (crit12 F2, F3): a run with RK_SYSTEM_PYTHON or
# RK_SYSTEM_BASH set (a pass on other tools) writes a stamp the hook's run, which
# has no override, does not reuse; so does another version of a system tool
branch sysstamp
commit notes.txt 'system tools in the key' 'notes: system tools key'
mkdir "$T/fake" # links to the PATH tools: another path than /bin/bash, /usr/bin/python3
pybin="$(command -v python3)"
ln -s "$pybin" "$T/fake/python3"
ln -s "$(command -v bash)" "$T/fake/bash"
expect 0 'PASS, stamp [0-9a-f]{12} written' 'RK_SYSTEM_PYTHON set: the run writes a stamp' \
  env RK_SYSTEM_PYTHON="$T/fake/python3" bash scripts/release_check.sh
expect 0 'PASS reused' 'the same override finds its stamp' \
  env RK_SYSTEM_PYTHON="$T/fake/python3" bash scripts/release_check.sh --reuse
expect 0 'version ok' 'RK_SYSTEM_PYTHON: a run without it does not reuse that stamp' full
commit notes.txt 'system bash in the key' 'notes: system bash key'
expect 0 'PASS, stamp [0-9a-f]{12} written' 'RK_SYSTEM_BASH set: the run writes a stamp' \
  env RK_SYSTEM_BASH="$T/fake/bash" bash scripts/release_check.sh
expect 0 'version ok' 'RK_SYSTEM_BASH: a run without it does not reuse that stamp' full
fakepy() { # <version>: a python3 that reports this version for -V and else runs the real one
  printf '#!/bin/sh\n[ "$1" = -V ] && { echo "Python %s"; exit 0; }\nexec %s "$@"\n' "$1" "$pybin" >"$T/fake/pyver"
  chmod +x "$T/fake/pyver"
}
commit notes.txt 'system python version in the key' 'notes: system python version'
fakepy 3.9.6
expect 0 'PASS, stamp [0-9a-f]{12} written' 'a system python of one version: the run writes a stamp' \
  env RK_SYSTEM_PYTHON="$T/fake/pyver" bash scripts/release_check.sh
expect 0 'PASS reused' 'the same system python version finds the stamp' \
  env RK_SYSTEM_PYTHON="$T/fake/pyver" bash scripts/release_check.sh --reuse
fakepy 3.9.7
expect 0 'version ok' 'another version of the system python: no reuse' \
  lacks 'PASS reused' env RK_SYSTEM_PYTHON="$T/fake/pyver" bash scripts/release_check.sh --reuse

# system pass: suites run again with /bin/bash and /usr/bin/python3 in a bare
# environment when the tools on PATH are others; PROBE_LEAK marks the PATH pass
SYSPATH=/usr/bin:/bin:/usr/sbin:/sbin
branch syspass
put tests/test-env.sh '[ -n "${PROBE_LEAK:-}" ] || { [ "$BASH" = /bin/bash ] && [ "$PATH" = '"$SYSPATH"' ]; }'
commit tests/test_env.py 'import os, sys; sys.exit(0 if "PROBE_LEAK" in os.environ or os.environ["PATH"] == "'"$SYSPATH"'" else 1)' \
  'scripts: env suites'
mkdir "$T/other" # a python3 that is not the system file, so the tools differ
printf '#!/bin/sh\nexec /usr/bin/python3 "$@"\n' >"$T/other/python3"
chmod +x "$T/other/python3"
if [ -x /bin/bash ] && [ -x /usr/bin/python3 ]; then
  expect 0 'suite ok tests/test_env.py \(system\)' 'system pass when the PATH tools differ' \
    env PROBE_LEAK=1 PATH="$T/other:$PATH" bash scripts/release_check.sh
  expect 0 'are the system ones, one pass' 'one pass when the PATH tools are the system ones' \
    env PROBE_LEAK=1 PATH="$SYSPATH:$T/bin" bash scripts/release_check.sh
  # suites that pass only while PROBE_LEAK is set: the system pass must fail
  commit tests/test_leak.py 'import os, sys; sys.exit(0 if "PROBE_LEAK" in os.environ else 1)' \
    'scripts: leak suite (python)'
  expect 1 'FAIL suite tests/test_leak.py \(system\)' 'python suite: bare environment in the system pass' \
    env PROBE_LEAK=1 PATH="$T/other:$PATH" bash scripts/release_check.sh
  git rm -q tests/test_leak.py # so the failure below is the bash suite's
  commit tests/test-leak.sh '[ -n "${PROBE_LEAK:-}" ]' 'scripts: leak suite (bash)'
  expect 1 'FAIL suite tests/test-leak.sh \(system\)' 'bash suite: bare environment in the system pass' \
    env PROBE_LEAK=1 PATH="$T/other:$PATH" bash scripts/release_check.sh
fi
expect 0 'system pass SKIPPED' 'no system python: system pass skipped' \
  env PROBE_LEAK=1 RK_SYSTEM_PYTHON="$T/none" bash scripts/release_check.sh

# DB-279: a tree whose plain-shell proof and suite runs (6a, 6) all passed, the system
# pass included, gets a marker <git common dir>/rk-gate/suites-<key>; the key holds
# the tree, not the commits. A later run on that tree skips 6a and 6 in one line;
# RK_GATE_FULL=1, a changed file or a changed gate runs them; a FAIL or a skipped
# system pass writes none. The links in $T/fake are the PATH tools: one pass anywhere.
export RK_SYSTEM_BASH="$T/fake/bash" RK_SYSTEM_PYTHON="$T/fake/python3"
nmarks() { { ls "$R/.git/rk-gate" 2>/dev/null || true; } | { grep -c '^suites-' || true; }; }
branch scache
bump 0.1.1
commit tests/test-cache.sh 'true' 'scripts: a suite for the marker'
m0="$(nmarks)"
expect 0 'suite ok tests/test-cache\.sh' 'suite marker: a new tree runs its suites' gate
expect 0 "^$((m0 + 1))\$" 'suite marker: a passing run writes one' nmarks
expect 0 'suites skipped: tree [0-9a-f]{12} passed them 20[0-9-]+ .*; RK_GATE_FULL=1 runs them$' \
  'suite marker: the same tree skips them, in one line' lacks 'suite ok' gate
mkdir "$T/pathpy" # the same python3 under another path, first on PATH: one pass still
ln -s "$pybin" "$T/pathpy/python3"
expect 0 'suite ok tests/test-cache\.sh' 'suite marker: another python3 first on PATH runs them' \
  env PATH="$T/pathpy:$PATH" bash scripts/release_check.sh
git checkout -q -B scache-merge "$(git commit-tree 'scache^{tree}' -p origin/main -p scache -m 'release')"
expect 0 'PASS, stamp [0-9a-f]{12} written' 'suite marker: the release merge, same tree: reused, stamped' \
  lacks 'suite ok' gate
expect 0 'suite ok tests/test-cache\.sh' 'suite marker: RK_GATE_FULL=1 runs them' fgate
printf '# changed\n' >>scripts/release_check.sh
expect 0 'suite ok tests/test-cache\.sh' 'suite marker: a changed gate script runs them' gate
git checkout -q -- scripts/release_check.sh
commit notes.txt 'another tree' 'notes: another tree'
expect 0 'suite ok tests/test-cache\.sh' 'suite marker: a changed file runs them' gate
# DB-279: by default as many suites at a time as CPUs, at most 6; a fake getconf names the CPUs
mkdir "$T/cpu"
for c in 12:6 3:3; do
  printf '#!/bin/sh\necho %s\n' "${c%:*}" >"$T/cpu/getconf"
  chmod +x "$T/cpu/getconf"
  expect 0 "suite runs: 1, at most ${c#*:} at a time" "${c%:*} CPUs: at most ${c#*:} suites at a time" \
    env PATH="$T/cpu:$PATH" RK_GATE_FULL=1 bash scripts/release_check.sh
done
commit notes.txt 'a third tree' 'notes: third tree'
m0="$(nmarks)"
expect 0 'PASS \(no stamp: .*system pass skipped' 'suite marker: a run without the system pass' \
  env RK_SYSTEM_PYTHON="$T/none" bash scripts/release_check.sh
expect 0 "^$m0\$" 'suite marker: a run without the system pass writes none' nmarks
commit tests/test-cfail.sh 'exit 1' 'scripts: a failing suite'
expect 1 'FAIL suite tests/test-cfail\.sh' 'suite marker: a failing suite' gate
expect 0 "^$m0\$" 'suite marker: a failing suite writes none' nmarks

# DB-280: --landing (a task lands on dev) runs every check but the version bump rule
# of step 1; the manifests still equal VERSION; it writes no stamp, but the suite marker
branch landing
commit adapters/plugin/README.md 'landing readme' 'plugin: readme, no bump'
expect 1 'FAIL adapters/plugin changed .* version 0.1.0' 'landing: without --landing the bump rule fails' gate
n0="$(nstamps)"
m0="$(nmarks)"
expect 0 'PASS \(no stamp: landing run\)' 'landing: --landing passes an unbumped change, no stamp' gate --landing
expect 0 "^$n0\$" 'landing: no stamp written' nstamps
expect 0 "^$((m0 + 1))\$" 'landing: the suite marker is written' nmarks
expect 0 'release_check: landing run' 'landing: one line says so' gate --landing
branch landvmis
commit adapters/plugin/.claude-plugin/plugin.json '{"name": "research-kit", "version": "0.1.1"}' \
  'plugin: 0.1.1, VERSION left'
expect 1 'FAIL .*plugin.json has version 0.1.1 but src/research_kit/VERSION has 0.1.0' \
  'landing: a manifest unequal to VERSION still fails' gate --landing
# D-695: --rules is --landing without the suites; the rules still hold
branch rules
commit adapters/plugin/README.md 'rules readme' 'plugin: readme, no bump'
commit tests/test-rfail.sh 'exit 1' 'scripts: a failing suite'
expect 1 'FAIL suite tests/test-rfail\.sh' 'rules: --landing runs the failing suite' gate --landing
m0="$(nmarks)"
expect 0 'PASS \(no stamp: landing run\)' 'rules: --rules runs no suite' gate --rules
expect 0 "^$m0\$" 'rules: no suite marker written' nmarks
commit README.md 'run rk.py' 'a core path'
expect 1 '^README.md:1:' 'rules: a broken rule still fails' gate --rules
unset RK_SYSTEM_BASH RK_SYSTEM_PYTHON

# a linked worktree finds the main checkout's denylist
git worktree add -q "$T/wt" -b wt origin/main
(
  failed=0 # the subshell reports only its own failures
  cd "$T/wt"
  commit notes.txt 'plain' 'notes: wt'
  expect 0 "denylist $R/docs/private/denylist.txt" 'worktree finds the denylist' anon
  commit notes.txt 'quuxington' 'notes: wt term'
  expect 1 'HIT denylist' 'worktree catches a term' anon
  exit "$failed"
) || failed=$((failed + $?))

# pre-push hook: real pushes to a bare remote
git init -q --bare "$T/remote.git"
git remote add origin "$T/remote.git"
git push -q origin main
git config core.hooksPath scripts/githooks
expect nz 'push refused' 'hook refuses a new branch with a term' git push -q origin content
expect 0 - 'hook passes a clean new branch' git push -q origin clean
git checkout -q clean
commit notes.txt 'quuxington' 'notes: term on pushed branch'
expect nz 'push refused' 'hook refuses an update with a term' git push -q origin clean
git reset -q --hard HEAD~1
commit notes.txt 'still plain' 'notes: plain update'
expect 0 - 'hook passes a clean update' git push -q origin clean
expect 0 - 'hook skips a branch deletion' git push -q origin :clean
git tag -a v8 -m 'release for quuxington' origin/main
expect nz 'push refused' 'hook refuses an annotated tag on a pushed commit' git push -q origin v8
git tag zorblax-1 origin/main
expect nz 'push refused' 'hook refuses a tag name on a pushed commit' git push -q origin zorblax-1
git tag -a v7 -m 'release' origin/main
expect 0 - 'hook passes a clean tag on a pushed commit' git push -q origin v7
git tag -d v8 zorblax-1 >/dev/null
git branch -q quuxington-notes clean
expect nz 'push refused' 'hook refuses a branch name with a term' git push -q origin quuxington-notes
expect nz 'push refused' 'hook refuses a remote ref name with a term' \
  git push -q origin clean:refs/heads/zorblax-x
# a refusal prints the anon call as the hook ran it, so a refusal caused by a
# ref name or a tag text repeats by hand: allowlist ref, both names, range
branch quuxington-r16
commit notes.txt 'plain, term only in the branch name' 'notes: r16 branch'
L="$(git rev-parse HEAD)"
expect nz "rerun: scripts/anon_check\.sh --allow-from $L --name refs/heads/quuxington-r16 --name refs/heads/quuxington-r16 .*$L" \
  'hook: the rerun line of a refused ref name holds the whole anon call' git push -q origin quuxington-r16
git tag -a r16tag -m 'release for quuxington' origin/main
L="$(git rev-parse r16tag)"
expect nz "rerun: scripts/anon_check\.sh --allow-from $L --name refs/tags/r16tag --name refs/tags/r16tag --tag refs/tags/r16tag " \
  'hook: the rerun line of a refused tag text holds the whole anon call' git push -q origin r16tag
git tag -d r16tag >/dev/null
# a commit from before the allow list (0.1.x) gets the published one, and no term passes
old="$(git commit-tree -m 'before the list' "$(git mktree </dev/null)")"
expect 0 'allowlist from origin/main:' 'hook: a commit without an allow list gets the one of origin/main' \
  git push origin "$old:refs/heads/older"
old="$(git commit-tree -m 'for quuxington' "$(git mktree </dev/null)")"
expect nz 'HIT denylist' 'hook: a term in a commit without an allow list is refused' \
  git push -q origin "$old:refs/heads/older2"

# per ref: main and tags get the release gate, every other ref the anon check
# alone, a deletion no check; one failing ref refuses the whole push
# push_chk <ERE the output must not match, or -> [<ERE it must match>...] -- <git push args>
push_chk() {
  local forbid="$1" o rc=0 p
  local -a req=()
  shift
  while [ "$1" != -- ]; do
    req+=("$1")
    shift
  done
  shift
  o="$(git push -q "$@" 2>&1)" || rc=$?
  printf '%s\n' "$o"
  [ "$rc" -eq 0 ] || return "$rc"
  for p in ${req[@]+"${req[@]}"}; do
    grep -qE -- "$p" <<<"$o" || { echo "missing: $p"; return 1; }
  done
  [ "$forbid" = - ] || ! grep -qE -- "$forbid" <<<"$o"
}
rmain() { git --git-dir="$T/remote.git" rev-parse refs/heads/main; }
# main_is <sha>: the bare remote's main is <sha>; a pushed main would move it
# (the local origin/main moves with it, so it is no reference)
main_is() { [ "$(rmain)" = "$1" ]; }
branch relonly # fails only the version rule: plugin changed, version as on main
commit adapters/plugin/README.md 'readme' 'plugin: readme, no bump'
expect nz 'release_check: FAIL adapters/' 'hook: version rule refuses a push to main' \
  git push -q origin relonly:main
git tag relv relonly
expect nz 'release_check: FAIL adapters/' 'hook: version rule refuses a tag' git push -q origin relv
git tag -d relv >/dev/null
expect 0 - 'hook: other branch skips the release gate, gets the anon check' \
  push_chk 'release_check:' 'refs/heads/relonly -> refs/heads/relonly: anon_check ' -- origin relonly
# an update of that existing branch with a commit that fails the version rule:
# still the anon check alone, the release gate runs on main and tags only
commit adapters/plugin/README.md 'readme again' 'plugin: readme again, no bump'
expect 0 - 'hook: update of an existing other branch gets the anon check only' \
  push_chk 'release_check:' 'refs/heads/relonly -> refs/heads/relonly: anon_check ' -- origin relonly
branch termref
commit notes.txt 'quuxington' 'notes: term on an other ref'
expect nz 'HIT denylist' 'hook: other branch with a term is refused' git push -q origin termref
branch delme
commit notes.txt 'delete me' 'notes: to delete'
expect 0 - 'hook: other branch, clean, is pushed' git push -q origin delme
expect 0 - 'hook: deletion runs no check' \
  push_chk 'pre-push:|anon_check|release_check' -- origin :delme
branch gbase
commit notes.txt 'gbase' 'notes: gbase'
expect 0 - 'hook: base branch is pushed' git push -q origin gbase
git checkout -q -b gnew # new on the remote, cut from the pushed gbase
commit notes.txt 'gnew' 'notes: gnew'
expect 0 'anon_check: 1 commits' 'hook: new branch checks only its own commit' git push -q origin gnew
# several refs in one push; the earlier ref passes, the later one fails
branch cleanmain
commit notes.txt 'clean main update' 'notes: main update'
branch okother
commit notes.txt 'clean other' 'notes: other branch'
branch relonly2 # an other ref that would fail the version rule
commit adapters/plugin/README.md 'readme two' 'plugin: readme two, no bump'
m0="$(rmain)" # the remote's main before the refused pushes
expect nz 'HIT denylist' 'hook: a failing other ref refuses the whole push' \
  git push -q origin cleanmain:main termref
expect 0 - 'hook: the refused push left main alone' main_is "$m0"
expect nz 'release_check: FAIL adapters/' 'hook: a failing main refuses the whole push' \
  git push -q origin okother relonly:main
expect 0 - 'hook: the second refused push left main alone' main_is "$m0"
expect 1 - 'hook: the refused push left the clean ref out' \
  git --git-dir="$T/remote.git" rev-parse -q --verify refs/heads/okother
expect 0 - 'hook: main update and other ref in one push, each its own check' \
  push_chk - '-> refs/heads/main: release_check ' '-> refs/heads/relonly2: anon_check ' \
  -- origin cleanmain:main relonly2
expect 1 - 'hook: main_is can fail once main moved' main_is "$m0"
# a new branch is scanned for every commit not yet on the remote
branch ancterm # a term in an unpushed ancestor; the tip commit is clean
commit notes.txt 'quuxington' 'notes: term in an ancestor'
commit notes.txt 'plain again' 'notes: clean tip'
expect nz 'HIT denylist' 'hook: a term in an unpushed ancestor of a new branch is refused' \
  git push -q origin ancterm
# a stale tracking ref: the term commit once reached the remote unchecked
# (--no-verify), its branch is gone there, the local origin/leak is kept
branch leak
commit notes.txt 'quuxington' 'notes: term pushed unchecked'
expect 0 - 'hook: --no-verify pushes the term commit' git push -q --no-verify origin leak
git --git-dir="$T/remote.git" update-ref -d refs/heads/leak
git branch -q stale leak
expect nz 'HIT denylist' 'hook: a stale tracking ref does not hide a commit from a new branch' \
  git push -q origin stale
# an empty second remote lists nothing to exclude: every commit is scanned
git init -q --bare "$T/remote2.git"
git remote add second "$T/remote2.git"
branch newrem
commit notes.txt 'plain, second remote' 'notes: second remote'
n="$(git rev-list --count HEAD)"
expect 0 "anon_check: $n commits" 'hook: new branch on an empty remote is scanned in full' \
  git push -q second newrem
# the remote holds a tip the local repo lacks (pushed from a second clone)
git clone -q -b main "$T/remote.git" "$T/clone2"
git -C "$T/clone2" commit -q --allow-empty -m 'theirs'
git -C "$T/clone2" push -q origin HEAD:refs/heads/theirs
branch unknowntip
commit notes.txt 'plain, unknown tip on the remote' 'notes: unknown tip'
expect 0 'anon_check: 1 commits' 'hook: a remote tip the local repo lacks does not refuse a new branch' \
  git push -q origin unknowntip
# a force push over a remote tip this clone lacks: the hook says to fetch first
expect nz 'git fetch' 'hook: a force push over an unknown remote tip says git fetch first' \
  git push -q -f origin unknowntip:refs/heads/theirs
# a stale origin/main must not hide a commit from a tag or from a new main:
# a term commit reached the remote's main unchecked (--no-verify), the remote's
# main was then moved back, the local origin/main kept
m1="$(rmain)"
branch kleak
commit notes.txt 'quuxington' 'notes: term on a stale origin/main'
git push -q --no-verify origin kleak:main
git --git-dir="$T/remote.git" update-ref refs/heads/main "$m1"
commit notes.txt 'plain child' 'notes: clean child of the term commit'
git tag leaktag kleak
expect nz 'HIT denylist' 'hook: a stale origin/main does not hide a commit from a new tag' \
  git push -q origin leaktag
git init -q --bare "$T/remote3.git"
git remote add third "$T/remote3.git"
expect nz 'HIT denylist' 'hook: a stale origin/main does not hide a commit from a new main' \
  git push -q third kleak:main
git update-ref refs/remotes/origin/main "$m1" # later cases cut from a clean origin/main
# a failed ls-remote: the hook says so and scans the whole history
branch nolist
commit notes.txt 'plain, listing fails' 'notes: listing fails'
n="$(git rev-list --count HEAD)"
nolist() { # the hook called directly, with a URL ls-remote cannot reach
  printf 'refs/heads/nolist %s refs/heads/nolist %040d\n' "$(git rev-parse HEAD)" 0 |
    bash scripts/githooks/pre-push nowhere "$T/missing.git"
}
expect 0 'ls-remote .* failed; scanning all history' 'hook: a failed ls-remote is reported' nolist
expect 0 "anon_check: $n commits" 'hook: a failed ls-remote scans the whole history' nolist
# DB-217: a main push whose range already passed the gate reuses the stamp, in one line
branch hookreuse
bump 0.1.1
commit notes.txt 'reused by the hook' 'notes: hook reuse'
expect 0 'PASS, stamp [0-9a-f]{12} written' 'hook: the gate by hand stamps the range' gate "$(rmain)..HEAD"
expect 0 - 'hook: a main push reuses the PASS of its range' \
  push_chk 'version ok' 'release_check: PASS reused: stamp [0-9a-f]{12} written' -- origin hookreuse:main
# DB-217: one push scans once; the hook's anon check stands for the gate's (a manual
# gate still scans: 'gate stops on anon hit' above)
once() { # once <ERE> <cmd...>: the command passes and exactly one output line matches
  local o n
  o="$("${@:2}" 2>&1)" || { printf '%s\n' "$o"; return 1; }
  printf '%s\n' "$o"
  n="$(printf '%s\n' "$o" | grep -cE -- "$1" || true)"
  [ "$n" -eq 1 ]
}
branch anononce
commit notes.txt 'scanned once' 'notes: scanned once'
expect 0 'release_check: anon check done by the pre-push hook' 'hook: a main push runs the anon check once' \
  once '^anon_check: [0-9]+ commits' git push -q origin anononce:main
# F4 (crit12, D-401): a new remote ref (a tag, a first main) keeps the gate's own scan,
# a second net under the ls-remote limit (D-187): the hook's check and the gate's
twice() { # twice <ERE> <cmd...>: the command passes and exactly two output lines match
  local o n
  o="$("${@:2}" 2>&1)" || { printf '%s\n' "$o"; return 1; }
  printf '%s\n' "$o"
  n="$(printf '%s\n' "$o" | grep -cE -- "$1" || true)"
  [ "$n" -eq 2 ]
}
commit notes.txt 'scanned twice' 'notes: new tag scanned twice'
git tag anontag
expect 0 'release_check: PASS' 'hook: a push of a new tag runs the anon check twice' \
  twice '^anon_check: [0-9]+ commits' git push -q origin anontag

# D-693: a release push: main (the merge commit) and its annotated tag
branch rel
bump 0.2.0
commit notes.txt 'release work' 'core: 0.2.0'
mrel rel
git tag -a v0.2.0 -m 'research-kit 0.2.0'
expect 0 - 'hook: a release push gates main and the tag' \
  push_chk - '-> refs/heads/main: release_check ' '-> refs/tags/v0.2.0: release_check ' \
  'release_check: version ok' 'release_check: PASS reused' -- origin relmain:main v0.2.0
git tag -a v0.2.0-again -m 'research-kit 0.2.0' relmain
expect 0 - 'hook: a tag pushed after main has nothing left to gate' \
  push_chk 'version ok' 'release_check: no commits in range' -- origin v0.2.0-again
git tag -a old1 -m 'release for quuxington' relmain
expect nz 'HIT denylist .* tag old1 message' 'hook: such a tag still gets its message scanned' \
  git push -q origin old1
git tag -d old1 >/dev/null
branch relbad
commit adapters/plugin/README.md 'readme' 'plugin: readme, no bump'
mrel relbad
git tag -a v0.2.1 -m 'research-kit 0.2.1'
expect nz 'release_check: FAIL adapters/' 'hook: a tag pushed before main is gated' git push -q origin v0.2.1
git tag -d v0.2.1 >/dev/null

# the gate never acts on the repo named by inherited GIT_* variables: a suite
# that runs git in its own temp dir must not commit into the pushing repo
branch probe
# in the gate's own TMPDIR, which goes with the gate (macOS's bare mktemp -d ignores it, DB-297)
commit tests/test-probe.sh 'd="$(mktemp -d "$TMPDIR/probe.XXXXXX")" && cd "$d" && git init -q && git -c user.name=pat -c user.email=pat@example.invalid commit -q --allow-empty -m junk && git checkout -q -b junk' 'scripts: probe suite'
snap() { git rev-parse HEAD; git for-each-ref --format='%(refname) %(objectname)' refs/heads refs/tags; git status --porcelain; }
before="$(snap)"
expect 0 'suite ok tests/test-probe.sh' 'gate with GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE set' \
  env GIT_DIR="$R/.git" GIT_WORK_TREE="$R" GIT_INDEX_FILE="$R/.git/index" bash scripts/release_check.sh
[ "$(snap)" = "$before" ] || { failed=$((failed + 1)); echo "FAIL: gate changed the repo it was run on"; }
# the same through a real push from a linked worktree (git sets GIT_DIR there);
# RK_GATE_FULL=1: the run above stamped this range
git -C "$T/wt" tag probe-wt probe # a tag push runs the gate; a branch push does not
before="$(cd "$T/wt" && snap)"
expect 0 'suite ok tests/test-probe.sh' 'push from a linked worktree runs the suites safely' \
  env RK_GATE_FULL=1 git -C "$T/wt" push -q origin probe-wt
[ "$(cd "$T/wt" && snap)" = "$before" ] || { failed=$((failed + 1)); echo "FAIL: push from a worktree changed the repo"; }

# ---- set_tags.sh (D-715): the version tags GitHub sets at a push of main ----
git init -q -b main "$T/tags"
cd "$T/tags"
release() { # <version in the commit's name> <VERSION> <text>
  put src/research_kit/VERSION "$2"
  commit notes.txt "$3" "research-kit $1"
}
tags() { git for-each-ref --format='%(refname:short) %(objectname)' refs/tags; }
sets() { # sets <tags expected afterwards>: the script passes and leaves exactly these
  bash "$S/set_tags.sh" && [ "$(tags)" = "$1" ] || { tags; return 1; }
}
release 0.1.0 0.1.0 one
one="v0.1.0 $(git rev-parse HEAD)"
expect 0 - 'tags: a release commit without a tag gets one on it' sets "$one"
expect 0 - 'tags: a second run changes nothing' sets "$one"
commit notes.txt two 'notes: research-kit 9.9.9'
commit notes.txt three 'research-kit 9.9.9 follow-up'
expect 0 - 'tags: a later ordinary commit on main gets none and stays green' sets "$one"
git tag v0.2.0 HEAD
two="$one"$'\n'"v0.2.0 $(git rev-parse HEAD)"
release 0.2.0 0.2.0 four
expect 0 - 'tags: a tag that exists stays where it is' sets "$two"
release 0.3.0 0.3.0 five
release 0.3.0 0.3.0 six
three="$two"$'\n'"v0.3.0 $(git rev-parse HEAD)"
expect 0 - 'tags: of two commits with one release name the newer gets the tag' sets "$three"
release 0.4.0 0.3.0 seven
wrong='says 0\.4\.0, VERSION says 0\.3\.0: no tag'
expect 1 "$wrong" 'tags: a VERSION that differs at the tip is an error' bash "$S/set_tags.sh"
[ "$(tags)" = "$three" ] || { failed=$((failed + 1)); echo "FAIL: tags: a tag was set for a wrong VERSION"; }
release 0.5.0 0.5.0 eight
four="$three"$'\n'"v0.5.0 $(git rev-parse HEAD)"
expect 0 "$wrong" 'tags: an older wrong VERSION does not stop a later release' sets "$four"
git checkout -q -b side
commit src/research_kit/VERSION 0.6.0 'kit 0.6.0: version bump'
git checkout -q main
git merge -q --no-ff --no-edit side # git's own name: the -m was forgotten
expect 1 "no tag v0\.6\.0: the newest release has no commit named 'research-kit 0\.6\.0'" \
  'tags: a release under another name is an error' bash "$S/set_tags.sh"
# two releases untagged at once, as in the first run: the older one on a side branch,
# from the time before the VERSION file
git init -q -b main "$T/tags2"
cd "$T/tags2"
commit notes.txt one 'base'
git checkout -q -b side
commit notes.txt two 'research-kit 0.1.0+hotfix'
older="v0.1.0+hotfix $(git rev-parse HEAD)"
git checkout -q main
git merge -q --no-ff --no-commit side
release 0.2.0 0.2.0 three
both="$older"$'\n'"v0.2.0 $(git rev-parse HEAD)"
expect 0 - 'tags: two missing tags, each on its own commit' sets "$both"
expect nz 'unknown date format' 'tags: a failing git log is an error' env GIT_CONFIG_COUNT=1 \
  GIT_CONFIG_KEY_0=log.date GIT_CONFIG_VALUE_0=bogus bash "$S/set_tags.sh"

echo "test-release-check: $passed passed, $failed failed"
[ "$failed" -eq 0 ]
