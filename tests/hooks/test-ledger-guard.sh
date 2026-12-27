#!/bin/bash
# Self-check for the ledger guard (rk hook pre-tool through the launcher rk-hook.sh):
# t <deny|none> <tool_name> <tool_input field> <value>
# (string value), tj <deny|none> <tool_name> '<tool_input JSON>'.
# Prints FAIL lines, exits 1 on any.
# DB-297: every temp folder of this suite lies in $TOP. A green run removes exactly that folder,
# any other keeps it and prints its path. (macOS's mktemp -d ignores TMPDIR: name the place.)
# HOOKS, SCRIPTS, PLUGIN: the code under test; X, native, unixy, runnable: what differs
# on Windows (test_stand_in.py)
SH="$(python3 -I "$(dirname "$0")/../test_stand_in.py" sh)" && eval "$SH" || exit 1
TOP="$(mktemp -d)" && TOP="$(native "$TOP")" || exit 1
readonly TOP; green=""; export HUNG="$TOP/hung"  # PATIENT waits long until something hangs
trap 'if [ -n "$green" ]; then rm -rf -- "$TOP"; else echo "test folder kept: $TOP"; fi' EXIT
mktemp() { command mktemp "$@" "$TOP/tmp.XXXXXXXXXX"; }
export CLAUDE_PLUGIN_ROOT="$PLUGIN"
RK="$SCRIPTS/rk.py"
# 0.3.2 (D-421): $G is the launcher entered as the 0.3.1 wrapper was (a shim adds the event);
# the rk under test runs the hook (RK_HOOK_BIN, N1), RK_BIN stays the inner rk below. Both
# wait long for a slow git, ps or rk (PATIENT); a row about such a limit sets REAL_LIMITS=1
G="$(mktemp -d)/ledger-guard.sh"
printf '#!/bin/bash\nexec "$BASH" "%s" pre-tool\n' "$HOOKS/rk-hook.sh" > "$G"
export RK_HOOK_BIN="$(mktemp -d)/rk"
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$RK" > "$RK_HOOK_BIN"; chmod +x "$RK_HOOK_BIN"
export RK_INDEX_DIR="$(mktemp -d)"  # the guard calls recall: never the user's cache (crit1 F4)
export XDG_CACHE_HOME="$(mktemp -d)"  # R18 session state: never the user's ~/.cache
export CLAUDE_CONFIG_DIR="$(mktemp -d)"  # D-313: never the user's installed_plugins.json
export HOME="$(mktemp -d)"; export USERPROFILE="$HOME"  # Windows: the home folder
unset CLAUDE_CODE_SESSION_ID RK_SESSION_ID CODEX_THREAD_ID OPENCODE_SESSION_ID VIBE_SESSION RK_VIBE_PID RK_HARNESS
# R4: the guard runs the code under test through RK_BIN (I3), never an rk found on PATH
RK_BIN="$(mktemp -d)/rk$X"; export RK_BIN
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$RK" > "$RK_BIN"; runnable "$RK_BIN"
fail=0
decision() { "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecision // empty'; }
t() {
  local got
  got="$(jq -n --arg t "$2" --arg f "$3" --arg v "$4" --arg c "${CWD:-/nowhere}" '{tool_name:$t,tool_input:{($f):$v},cwd:$c}' | decision)"
  got="${got:-none}"
  [ "$got" = "$1" ] || { echo "FAIL want=$1 got=$got root=$CLAUDE_PROJECT_DIR: $2 $3=$4"; fail=1; }
}
tj() {
  local got
  got="$(jq -n --arg t "$2" --argjson i "$3" '{tool_name:$t,tool_input:$i,cwd:"/nowhere"}' | decision)"
  got="${got:-none}"
  [ "$got" = "$1" ] || { echo "FAIL want=$1 got=$got: $2 $3"; fail=1; }
}
reason() {
  jq -n --arg t "$1" --arg f "$2" --arg v "$3" '{tool_name:$t,tool_input:{($f):$v}}' |
    "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty'
}

R="$(mktemp -d)"
mkdir -p "$R/pm" && new_ledger "$R"
python3 -I "$RK" add task "work" --owner sr1 --note n --desc d --repo "$R" >/dev/null
python3 -I "$RK" add task "old" --note n --desc d --repo "$R" >/dev/null
python3 -I "$RK" close T-2 --note done --desc "Test task closed." --repo "$R" >/dev/null
export CLAUDE_PROJECT_DIR="$R"

deny_cases() {
  t "$1" Agent prompt $'You are sr1\nDELIVERABLE: x'
  t "$1" Agent prompt $'DELIVERABLE: x\nTASK: T-9'
  t "$1" SendMessage message $'DELIVERABLE: x\nTASK: T-2'
  t "$1" Edit file_path "$R/pm/ledger.jsonl"
  t "$1" Write file_path "$R/pm/STATUS.md"
  t "$1" Edit file_path "$R/pm/Status.md"
  t "$1" MultiEdit file_path "$R/pm/ledger.jsonl"
}
deny_cases deny
# hunt finding 3: a session started in a subfolder of the repo (CLAUDE_PROJECT_DIR is the
# launch folder): the guard finds the ledger above it, as rk does
mkdir -p "$R/paper/draft"
CLAUDE_PROJECT_DIR="$R/paper/draft" deny_cases deny

# pass: open task named, chat without DELIVERABLE, object message, other files, other tools
t none Agent prompt $'You are sr1\nDELIVERABLE: x\nTASK: T-1'
grep -q '^status: running' <<<"$(python3 -I "$RK" show T-1 --repo "$R")" ||
  { echo "FAIL T-1 not running after a passing brief"; fail=1; }
t none Agent prompt 'look up one fact, no brief'
# T-601: a command the guard would refuse a teammate: the brief passes, the lead is told
said() { jq -n --arg v "$1" '{tool_name:"Agent",tool_input:{prompt:$v}}' | "$BASH" "$G" |
  jq -r '.hookSpecificOutput | (.permissionDecision // "no decision") + ": " + (.additionalContext // "")'; }
case "$(said $'DELIVERABLE: x\nTASK: T-1\n```sh\ncurl -s u\n```')" in
  "no decision: note: a teammate's guard will refuse this line of the brief: \`curl -s u\`; see "*) ;;
  *) echo "FAIL a brief with a refused command: no note to the lead"; fail=1;; esac
t none SendMessage message 'DONE, report at r.md'
tj none SendMessage '{"to":"sr1","message":{"type":"shutdown_request"}}'
t none Edit file_path "$R/pm/README.md"
t none Write file_path "$R/pm/ledger.jsonl.bak"
t none Bash command 'ls'

case "$(reason Edit file_path "$R/pm/ledger.jsonl")" in
  *"\"$RK_BIN\""*) ;; *) echo "FAIL edit reason lacks the rk path"; fail=1;; esac
er="$(reason Edit file_path "$R/pm/ledger.jsonl")"   # every write command named, doctor named for a broken line
for w in add start close drop shelve reopen set supersede reref stage-close import; do
  case "$er" in *"|$w|"*|*"<$w|"*|*"|$w>"*) ;; *) echo "FAIL edit reason lacks command: $w"; fail=1;; esac
done
case "$er" in *"$RK_BIN\" doctor"*"names the line"*) ;; *) echo "FAIL edit reason does not name rk doctor"; fail=1;; esac
case "$er" in *"by hand outside Claude"*) ;; *) echo "FAIL edit reason lacks the by-hand clause"; fail=1;; esac
# DB-164: the sentence also says the copy stays guarded by its names (no hand edit of it)
case "$er" in *"by hand outside Claude, so ask the user. A scratch copy for a test: copy the whole pm folder into a folder outside the repo (cp -R pm <dir>/). The copy is guarded by its file names too: change it only through rk with --repo <dir>, never by hand.") ;;
  *) echo "FAIL edit reason lacks the scratch copy (DB-160)"; fail=1;; esac
case "$(reason Agent prompt $'DELIVERABLE: x')" in
  "refused:"*"TASK: T-"*) ;; *) echo "FAIL brief reason text"; fail=1;; esac

# hunt finding 10: an edit through a symlink to a guarded file, or through a linked folder
[ -z "$X" ] || mkdir "$R/pm/stages"  # Windows: no link to what is not there
ln -s "$R/pm/ledger.jsonl" "$R/entries.jsonl"; ln -s "$R/pm" "$R/data"; ln -s "$R/pm/stages" "$R/st"
t deny Edit file_path "$R/entries.jsonl"; t deny Write file_path "$R/data/STATUS.md"
t deny MultiEdit file_path "$R/data/inbox.jsonl"; t deny Edit file_path "$R/st/03b/LEDGER.md"
t none Edit file_path "$R/data/README.md"; t none Write file_path "$R/entries2.jsonl"

# path spellings: relative, doubled slash, /./ (normalised before matching)
t deny Edit file_path "pm/ledger.jsonl"
t deny Write file_path "$R/pm//ledger.jsonl"
t deny Edit file_path "$R/pm/./ledger.jsonl"
t deny Write file_path "$R//pm/.//./STATUS.md"

# the weekly files: everything below pm/ledger/ and the folder itself, whatever the name.
# The shell lines are only judged, never run
W="pm/ledger/2026/12-W52-ledger.jsonl"
for f in "$W" "pm/ledger/2026/12-W52-ledger (conflicted copy) [2].jsonl" pm/ledger pm/ledger/2026 \
  'PM\Ledger\2026\12-W52-ledger.jsonl' "pm/ledger./2026/x.jsonl"; do
  t deny Edit file_path "$R/$f"; t deny Write file_path "$R/$f"
done
for f in src/pm/ledger.py pm/ledger-notes/x.md pm/ledgers/x.jsonl; do t none Edit file_path "$R/$f"; done
for c in "echo x > $W" "echo x >> $W" "sed -i '' 's/a/b/' $W" "mv $W /tmp/old" "mv /tmp/new $W" \
  "cp /tmp/x $W" "echo x >> 'pm/ledger/2026/12-W52-ledger (conflicted copy) [2].jsonl'" \
  "mv pm/ledger /tmp/old" "cp -R x pm/ledger" "cd pm/ledger/2026 && echo x >> 12-W52-ledger.jsonl" \
  'cd "$D" && echo x >> 12-W52-ledger.jsonl' 'cd "$D" && echo x >> "12-w52-ledger (1).jsonl"' \
  "rm $W" "rm -r pm/ledger"; do
  t deny Bash command "$c"
done
for c in "grep x $W" "cat $W | head" "cp -R pm/ledger /tmp/copy/" "cp $W /tmp/copy.jsonl" \
  "echo x >> src/pm/ledger.py" "echo x > pm/ledger-notes/a" 'cd "$D" && echo x >> notes-ledger.jsonl'; do
  t none Bash command "$c"
done
# a program's own module or folder of that name is not the ledger (crit87 1a, 1c)
for f in src/pm/ledger/models.py src/pm/ledger/sub/a.py; do
  t none Edit file_path "$R/$f"; t none Write file_path "$R/$f"
done
for c in "sed -i '' 's/a/b/' src/pm/ledger/models.py" "mv /tmp/x src/pm/ledger/models.py" \
  'cd "$X" && cp -R src/ledger out' 'cd "$X" && mv src/ledger src/books' \
  'cd "$D" && echo x >> 12-w52-ledger-report.jsonl.md'; do
  t none Bash command "$c"
done
for c in "cp a.py src/pm/ledger/" 'cd "$X" && ln -s ../data/ledger ledger' "rm -r pm/ledger/*" \
  "echo x >> pm/ledger/other.jsonl" 'cd "$D" && echo x >> "Copy of 12-W52-ledger.jsonl"' \
  'mv pm/ledger/$Y /tmp/x' 'mv pm/ledger/{2025,2026} /tmp/x' 'cp -R /tmp/new/. pm/ledger/$Y' \
  'cd "$X" && mv ../../ledger old' 'cd "$X" && mv ledger/ old'; do  # crit87, round 2: 2, 3
  t deny Bash command "$c"
done
# in the ledger's folders, a target the shell still changes may be any of its files (DB-378)
# a cd before ; needs the folder; only beside rk's ledger.jsonl is it the ledger's
D="$(mktemp -d)"; mkdir -p "$D/pm/ledger/2026" "$D/docs" "$D/src/pm/ledger"; : > "$D/pm/ledger.jsonl"
export CWD="$D"
for c in "cd '$D/pm/ledger/2026'; for f in *.jsonl; do sed -i '' s/a/b/ \"\$f\"; done" \
  'cd pm/ledger/2026 && tee $f' 'cd pm/ledger/2026 && tee {a,b}-ledger.jsonl' \
  'cd pm/ledger && echo x >> "$f"' 'cd pm/ledger && mv 2026 "$old"' \
  'cd pm/ledger/2026 && cp /tmp/x "$(cat n)"' 'cd pm/ledger && sed -i "" s/a/b/ $y/*' \
  'cd pm/ledger/2026 && mv x.tmp "old/$f"'; do
  t deny Bash command "$c"
done
for c in "for f in *.jsonl; do sed -i '' s/a/b/ \"\$f\"; done" 'cd docs && tee $f' \
  "cd '$D/docs'; for f in *.jsonl; do sed -i '' s/a/b/ \"\$f\"; done" \
  'cd pm/notes && tee {a,b}.md' "cd '$D/pm/ledger/2026'; for f in *.jsonl; do cat \"\$f\"; wc -l \$f; done" \
  'cd pm/ledger/2026 && cp "$f" /tmp/' 'cd pm/ledger/2026 && cat $f > /tmp/$f' \
  'cd pm/ledger/2026 && cat $f | tee ~/copy.txt' 'cd pm/ledger/2026 && cat $f > ../../../x/$f'; do
  t none Bash command "$c"
done
# a loop over the ledger from the project's folder; a cd outside a nested line (crit87 r5)
for c in "for f in pm/ledger/*/*.jsonl; do sed -i '' s/a/b/ \"\$f\"; done" \
  "for f in pm/ledger/*/*.jsonl; do sed -i '' s/a/b/ \"\${f}\"; done" \
  'for f in pm/ledger/*/*.jsonl; do jq -c . $f > $f.new && mv $f.new $f; done' \
  'for f in pm/ledger/2026/*.jsonl; do echo x >> "$f"; done' \
  "cd pm && for f in ledger/*/*.jsonl; do sed -i '' s/a/b/ \$f; done" \
  "cd pm/ledger/2026; bash -c 'tee \$f'" "cd pm/ledger/2026 && sh -c 'tee \$f'" \
  "cd pm/ledger/2026; eval 'tee \$f'" "cd pm; bash -c 'cd ledger/2026; tee \$f'"; do
  t deny Bash command "$c"
done
for c in 'for f in pm/ledger/*/*.jsonl; do wc -l $f; done > $OUT' \
  'for f in pm/ledger/*/*.jsonl; do wc -l $f; done > "${OUT}"' \
  'for f in pm/ledger/*/*.jsonl; do cp $f /tmp/x/; done' \
  'for f in pm/ledger/*/*.jsonl; do cp $f $OUT/; done' \
  'for f in pm/ledger/*/*.jsonl; do jq . $f > /tmp/$(basename $f); done' \
  'for f in pm/ledger/*/*.jsonl; do jq . $f > "$(mktemp)"; done' \
  "for f in pm/ledger/*/*.jsonl; do wc -l \$f; done; for g in src/*; do sed -i '' s/a/b/ \$g; done" \
  "for f in pm/*; do sed -i '' s/a/b/ \$f; done" 'for f in pm/ledger/*/*.jsonl; do grep x $f; done' \
  "cd src/pm/ledger && for f in *.py; do sed -i '' s/a/b/ \"\$f\"; done" 'cd src/pm/ledger && tee $f' \
  "cd src/pm/ledger && sed -i '\$d' models.py" 'cd src/pm/ledger && mv {a,b}.py'; do
  t none Bash command "$c"
done
# each loop has its own list, also inside another one; the list may name the ledger itself
for c in "for d in a b; do for f in pm/ledger/*/*.jsonl; do sed -i '' s/a/b/ \$f; done; done" \
  "for f in pm/ledger.jsonl; do sed -i '' s/a/b/ \"\$f\"; done"; do
  t deny Bash command "$c"
done
for c in "for f in pm/ledger/*/*.jsonl; do wc -l \$f; done; for f in src/*; do sed -i '' s/a/b/ \$f; done" \
  "for f in src/*; do sed -i '' s/a/b/ \$f; done; for f in pm/ledger/*/*.jsonl; do wc -l \$f; done"; do
  t none Bash command "$c"
done
# a function before the loop that fills its variable: the line's first loop of that name counts
for c in "fix() { sed -i '' s/a/b/ \"\$f\"; }; for f in pm/ledger/*/*.jsonl; do fix; done" \
  "for i in 1 2; do sed -i '' s/a/b/ \$f; for f in pm/ledger/*/*.jsonl; do :; done; done"; do
  t deny Bash command "$c"
done
t none Bash command "fix() { sed -i '' s/a/b/ \"\$f\"; }; for f in src/*; do fix; done; for f in pm/ledger/*/*.jsonl; do wc -l \$f; done"
unset CWD
# a project whose own folder is .../pm/ledger/: judged below its root (crit87 1b)
P="$(mktemp -d)/pm/ledger"; mkdir -p "$P/pm"; : > "$P/pm/ledger.jsonl"
for f in README.md data.jsonl 2026/notes.md; do CLAUDE_PROJECT_DIR="$P" t none Edit file_path "$P/$f"; done
for f in pm/ledger.jsonl pm/ledger/2026/12-W52-ledger.jsonl; do
  CLAUDE_PROJECT_DIR="$P" t deny Edit file_path "$P/$f"
done
case "$(reason Edit file_path "$R/$W")" in
  *"pm/ledger/"*) ;; *) echo "FAIL weekly file reason does not name pm/ledger/"; fail=1;; esac

# generated stage record pm/stages/<one folder>/LEDGER.md: denied in every spelling
t deny Edit file_path "$R/pm/stages/03b/LEDGER.md"
t deny Write file_path "$R/pm/stages/03b/LEDGER.md"
t deny MultiEdit file_path "$R/pm/stages/03b/LEDGER.md"
t deny Edit file_path "$R/pm/stages/03b/ledger.md"
t deny Edit file_path "$R/PM/Stages/03b/Ledger.MD"
t deny Edit file_path "pm/stages/03b/LEDGER.md"
t deny Write file_path "$R/pm//stages//03b/LEDGER.md"
t deny Write file_path "$R/pm/./stages/./03b/./LEDGER.md"
t deny Edit file_path "$R//pm/stages/03b//LEDGER.md"
# the deny text says stage-close writes it
case "$(reason Edit file_path "$R/pm/stages/03b/LEDGER.md")" in
  *"written once by stage-close"*"$RK_BIN"*"new ledger entry in the current stage"*) ;; *) echo "FAIL stage LEDGER.md reason text"; fail=1;; esac
# it must not send the reader to run stage-close again (refused on a closed stage)
case "$(reason Edit file_path "$R/pm/stages/03b/LEDGER.md")" in
  *"again"*) echo "FAIL stage LEDGER.md reason says stage-close again"; fail=1;; esac
# not denied: other LEDGER.md files, deeper paths, near misses
t none Write file_path "$R/pm/waste/LEDGER.md"
t none Write file_path "$R/LEDGER.md"
t none Write file_path "$R/pm/LEDGER.md"
t none Write file_path "$R/docs/LEDGER.md"
t none Write file_path "$R/pm/stages/LEDGER.md"
t none Write file_path "$R/pm/stages/03b/notes/LEDGER.md"
t none Write file_path "$R/pm/stages/03b/LEDGER.md.bak"
t none Write file_path "$R/pm/stages/03b/MYLEDGER.md"
t none Write file_path "$R/pm/stages/03b/notes.md"
t none Write file_path "$R/xpm/stages/03b/LEDGER.md"
t none Write file_path "$R/pm/stages/a/xpm/stages/b/LEDGER.md"

# Windows spellings (D-131, PureWindowsPath): backslashes, drive letters, UNC, mixed
# separators, any case, doubled separators and . components
t deny Edit file_path 'C:\proj\pat\repo\pm\ledger.jsonl'
t deny Write file_path 'C:/proj/pat/repo\PM\Status.MD'
t deny MultiEdit file_path 'c:\r\pm\\.\ledger.jsonl'
t deny Write file_path 'pm\ledger.jsonl'
t deny Edit file_path '\\server\share\repo\pm\stages\03b\LEDGER.md'
t deny Edit file_path 'C:\r\PM\Stages\03b\ledger.md'
t deny Write file_path 'C:\r/pm\stages/03b\\LEDGER.md'
t none Write file_path 'C:\proj\pat\repo\pm\README.md'
t none Write file_path 'C:\r\pm\stages\03b\notes\LEDGER.md'
t none Write file_path 'C:\r\xpm\ledger.jsonl'
t none Write file_path 'C:\r\pm\stages\LEDGER.md'
t none Write file_path 'C:\r\pm\ledger.jsonl.bak'
case "$(reason Edit file_path 'C:\r\pm\ledger.jsonl')" in
  *"\"$RK_BIN\" doctor"*) ;; *) echo "FAIL windows path: reason text"; fail=1;; esac

# Windows aliases of the guarded files (A4 m3, DB-85): Win32 resolves them to the same
# file. Trailing dots/spaces, NTFS stream, 8.3 short name, \\?\ prefix, .. components
t deny Edit file_path 'C:\r\pm\ledger.jsonl.'
t deny Edit file_path 'C:\r\pm\ledger.jsonl '
t deny Write file_path 'C:\r\pm\ledger.jsonl. .'
t deny Write file_path 'C:\r\pm\STATUS.md.'
t deny Edit file_path 'C:\r\pm\ledger.jsonl::$DATA'
t deny Edit file_path 'C:\r\pm\ledger.jsonl:stream'
t deny Edit file_path 'C:\r\pm\LEDGER~1.JSO'
t deny Edit file_path 'C:\r\pm.\ledger.jsonl'
t deny Edit file_path 'C:\r\pm\stages\03b\LEDGER.md.'
t deny Edit file_path 'C:\r\pm\stages.\03b \LEDGER.md'
t deny Edit file_path '\\?\C:\r\pm\ledger.jsonl'
t deny Edit file_path '\\?\UNC\server\share\r\pm\stages\03b\LEDGER.md'
t deny Edit file_path 'C:\r\pm\x\..\ledger.jsonl'
t deny Edit file_path '/repo/pm/x/../ledger.jsonl'
t none Write file_path 'C:\r\pm\ledger.jsonl.bak'
t none Write file_path 'C:\r\pm\LEDGER~1.BAK'
t none Write file_path 'C:\r\pm\x\..\README.md'
t none Write file_path 'C:\r\pm\..\ledger.jsonl'
t none Write file_path 'C:\r\pm\ledger.jsonl.x\README.md'
t none Write file_path '\\?\C:\r\pm\README.md'

# DF-3 R18: the viewer stores are written only through rk note / rk inbox, in every
# spelling the ledger guard covers
for f in viewer-notes.jsonl inbox.jsonl Viewer-Notes.JSONL INBOX.jsonl; do
  t deny Write file_path "$R/pm/$f"; t deny Edit file_path "$R/pm/$f"
  t deny MultiEdit file_path "$R/pm/$f"
done
t deny Write file_path "$R/pm/./inbox.jsonl"
t deny Edit file_path 'C:\r\pm\inbox.jsonl.'
t deny Edit file_path 'C:\r\pm\viewer-notes.jsonl::$DATA'
t deny Edit file_path 'C:\r\pm\VIEWER~1.JSO'
t deny Edit file_path 'C:\r\pm\INBOX~1.JSO'
t none Write file_path "$R/pm/notes.md"
t none Write file_path "$R/pm/inbox.jsonl.bak"
t none Write file_path "$R/inbox.jsonl"
nr="$(reason Write file_path "$R/pm/inbox.jsonl")"
case "$nr" in *"$RK_BIN\" note add"*) ;; *) echo "FAIL store reason lacks rk note: $nr"; fail=1;; esac
case "$nr" in *"$RK_BIN\" inbox"*) ;; *) echo "FAIL store reason lacks rk inbox: $nr"; fail=1;; esac
case "$nr" in *"suggestions. A scratch copy for a test: "*"(cp -R pm <dir>/). The copy is guarded by its file names too: "*"never by hand.") ;; *) echo "FAIL store reason lacks the scratch copy: $nr"; fail=1;; esac

# a lone surrogate in a brief (A4 m2, DB-85) must not crash the hook: the check still runs
# (T-9 does not exist: refused). The JSON is written raw, jq cannot make a lone surrogate.
got="$(printf '%s' '{"tool_name":"Agent","tool_input":{"prompt":"DELIVERABLE: x \ud800\nTASK: T-9"},"cwd":"/nowhere"}' | decision)"
[ "$got" = deny ] || { echo "FAIL lone surrogate in a brief: got=${got:-none}"; fail=1; }

# 0.3.2 W1: the rows "a wrapper without find-python.sh exits 0" (A4 m4, DB-85) went with
# the wrappers; test-rk-hook.sh pins the launcher's exit 0 for every event without rk

# WINDOWS (A4 m6, DB-85): true for MSYS / Cygwin / native Python (os.name is posix on the first two)
for p in win32 msys cygwin; do
  python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); sys.platform = sys.argv[2]
from research_kit.scripts import hook; sys.exit(not hook.constants.WINDOWS)' "${RK%/*}/../.." "$p" ||
    { echo "FAIL hook.WINDOWS is false for sys.platform=$p"; fail=1; }
done

# tabs and CRLF in a brief: open T-3 passes (and runs), done T-2 is refused
python3 -I "$RK" add task "crlf" --note n --desc d --repo "$R" >/dev/null
t none Agent prompt $'\t\tDELIVERABLE: x\r\n\tTASK: T-3\r\n'
grep -q '^status: running' <<<"$(python3 -I "$RK" show T-3 --repo "$R")" ||
  { echo "FAIL T-3 not running after a CRLF/tab brief"; fail=1; }
t deny SendMessage message $'DELIVERABLE: x\r\nTASK: T-2\r\n'

# inside a subagent (.agent_id set): briefs are not checked, the edit block stays
sub() {
  jq -n --arg t "$1" --arg f "$2" --arg v "$3" \
    '{tool_name:$t,tool_input:{($f):$v},agent_id:"a1",cwd:"/nowhere"}' |
    decision
}
[ -z "$(sub Agent prompt $'DELIVERABLE: lookup\nfind a DOI')" ] ||
  { echo "FAIL subagent brief without TASK was denied"; fail=1; }
[ -z "$(sub SendMessage message $'DELIVERABLE: x\nTASK: T-2')" ] ||
  { echo "FAIL subagent SendMessage was checked"; fail=1; }
[ "$(sub Edit file_path "$R/pm/ledger.jsonl")" = deny ] ||
  { echo "FAIL subagent edit of the ledger not denied"; fail=1; }

# DB-218, D-399: a pane teammate is its own session: its input has agent_type and no
# agent_id, as a lead started with --agent has. Its Claude Code process (CLAUDE_PID, counted
# while CLAUDE_CODE_SESSION_ID is the input's session_id) was started with --team-name
# and --agent-id (both, D-403).
mate() { # mate <CLAUDE_PID> <env session id> <tool> <field> <value>
  jq -n --arg t "$3" --arg f "$4" --arg v "$5" \
    '{tool_name:$t,tool_input:{($f):$v},agent_type:"general-purpose",session_id:"s-pane",cwd:"/nowhere"}' |
    env CLAUDE_PID="$1" CLAUDE_CODE_SESSION_ID="$2" "$BASH" "$G" |
    jq -r '.hookSpecificOutput.permissionDecision // empty'
}
[ "$(mate "" "" Agent prompt $'DELIVERABLE: lookup\nfind a DOI')" = deny ] ||
  { echo "FAIL agent_type alone skipped the brief check"; fail=1; }
TP="$(fake --team-name t --agent-id m@t --agent-type general-purpose)"
LP="$(fake --agent general-purpose)"
[ -z "$(mate "$TP" s-pane Agent prompt $'DELIVERABLE: lookup\nfind a DOI')" ] ||
  { echo "FAIL pane teammate helper brief without TASK was denied"; fail=1; }
[ -z "$(mate "$TP" s-pane SendMessage message $'DELIVERABLE: x\nTASK: T-2')" ] ||
  { echo "FAIL pane teammate SendMessage was checked"; fail=1; }
[ "$(mate "$TP" s-pane Edit file_path "$R/pm/ledger.jsonl")" = deny ] ||
  { echo "FAIL pane teammate edit of the ledger not denied"; fail=1; }
[ "$(mate "$LP" s-pane Agent prompt $'DELIVERABLE: lookup\nfind a DOI')" = deny ] ||
  { echo "FAIL a lead started with --agent skipped the brief check"; fail=1; }
[ "$(mate "$TP" s-other Agent prompt $'DELIVERABLE: lookup\nfind a DOI')" = deny ] ||
  { echo "FAIL CLAUDE_PID of another session counted"; fail=1; }
# H3: a lead whose command line merely holds --team-name (a prompt that mentions it)
# has no --agent-id: the lead's rules, its brief without TASK: is refused
MP="$(fake --team-name t)"
[ "$(mate "$MP" s-pane Agent prompt $'DELIVERABLE: lookup\nfind a DOI')" = deny ] ||
  { echo "FAIL --team-name without --agent-id skipped the brief check"; fail=1; }
# J1 (DB-225): a slow ps (killed after 2 s) is not a hung rk: the check answers "lead", and
# rk still runs for the rest of the hook call, so the brief naming an open task passes and
# starts it. If Call.look did not put `hung` back, the brief would be refused ("rk did
# not answer").
if [ -n "$X" ]; then
  echo "left out: a slow ps (rk starts none on Windows)"
else
SP="$(mktemp -d)"
# waited for, it would answer as ps does, after 60 s: a teammate, whose brief starts no task
printf '#!/bin/sh\nexec "%s" -I -c "import subprocess, sys, time; time.sleep(60); sys.exit(subprocess.call(sys.argv[1:]))" "%s" "$@"\n' "$(command -v python3)" "$(command -v ps)" >"$SP/ps"
chmod +x "$SP/ps"
SLOWT="$(python3 -I "$RK" add task "slow ps" --note n --desc d --repo "$R" | grep -o 'T-[0-9]*' | head -n 1)"
got="$(REAL_LIMITS=1 PATH="$SP:$PATH" mate "$TP" s-pane Agent prompt "DELIVERABLE: x"$'\n'"TASK: $SLOWT")"
[ -z "$SLOWT" ] || [ -z "$got" ] ||
  { echo "FAIL a slow ps left rk unusable: the lead's brief got '$got'"; fail=1; }
[ -n "$SLOWT" ] && grep -q '^status: running' <<<"$(python3 -I "$RK" show "$SLOWT" --repo "$R")" ||
  { echo "FAIL the brief after a slow ps did not start $SLOWT"; fail=1; }
fi
unfake "$TP" "$LP" "$MP"

# a ledger that has not moved: a brief is refused with the way out; edits stay denied
C="$(mktemp -d)"
mkdir -p "$C/pm" && printf '<<<<<<< HEAD\n' > "$C/pm/ledger.jsonl"
case "$(CLAUDE_PROJECT_DIR="$C" reason Agent prompt $'DELIVERABLE: x\nTASK: T-1')" in
  "refused:"*"rk migrate"*) ;; *) echo "FAIL brief in a project that has not moved"; fail=1;; esac
CLAUDE_PROJECT_DIR="$C" t deny Edit file_path "$C/pm/ledger.jsonl"

# session in a git worktree (.git file -> <main>/.git/worktrees/wt): the tool and the
# hook use the main checkout's ledger, not the worktree's stale copy
M="$(mktemp -d)"; W="$(mktemp -d)"
mkdir -p "$M/pm" "$M/.git/worktrees/wt" "$W/pm"
new_ledger "$M"; : > "$W/pm/ledger.jsonl"
printf 'gitdir: %s/.git/worktrees/wt\n' "$M" > "$W/.git"
(cd "$W" && python3 -I "$RK" add task "fresh in main" --note n --desc d >/dev/null)
CLAUDE_PROJECT_DIR="$W" t none Agent prompt $'DELIVERABLE: x\nTASK: T-1'
grep -q '^status: running' <<<"$(python3 -I "$RK" show T-1 --repo "$M")" ||
  { echo "FAIL worktree brief did not run T-1 in the main ledger"; fail=1; }
[ -s "$W/pm/ledger.jsonl" ] && { echo "FAIL worktree ledger copy was written"; fail=1; }
CLAUDE_PROJECT_DIR="$W" t deny Edit file_path "$M/pm/ledger.jsonl"
CLAUDE_PROJECT_DIR="$W" t deny Write file_path "$M/pm/STATUS.md"
CLAUDE_PROJECT_DIR="$W" t deny Edit file_path "$W/pm/ledger.jsonl"
# weekly files that lost pm/ledger.jsonl are guarded all the same
LW="$(mktemp -d)"; mkdir -p "$LW/pm/ledger/2026"; : > "$LW/pm/ledger/2026/12-W52-ledger.jsonl"
CLAUDE_PROJECT_DIR="$LW" t deny Edit file_path "$LW/pm/ledger/2026/12-W52-ledger.jsonl"
for c in 'for f in pm/ledger/2026/*.jsonl; do echo x >> $f; done' 'for f in pm/ledger.jsonl; do echo x >> $f; done'; do
  CWD="$LW" CLAUDE_PROJECT_DIR="$LW" t deny Bash command "$c"
done

# A5 (DB-80): a real linked worktree whose pm/ is local-only (untracked: the worktree has
# no pm/ at all); the hook still guards, and the brief check reads the main ledger
if command -v git >/dev/null 2>&1; then
  GM="$(mktemp -d)"; GW="$(mktemp -d)/wt"
  git -C "$GM" init -q &&
    git -C "$GM" -c user.email=t@t -c user.name=t -c commit.gpgsign=false commit -q --allow-empty -m init &&
    mkdir -p "$GM/pm" && new_ledger "$GM" && printf 'pm/\n' >> "$GM/.git/info/exclude" &&
    git -C "$GM" worktree add -q "$GW" -b wt ||
    { echo "FAIL linked worktree setup"; fail=1; }
  python3 -I "$RK" add task "wt job" --note n --desc d --repo "$GM" >/dev/null
  [ ! -e "$GW/pm" ] || { echo "FAIL local-only worktree has a pm/"; fail=1; }
  CLAUDE_PROJECT_DIR="$GW" t none Agent prompt $'DELIVERABLE: x\nTASK: T-1'
  grep -q '^status: running' <<<"$(python3 -I "$RK" show T-1 --repo "$GM")" ||
    { echo "FAIL local-only worktree brief did not run T-1 in the main ledger"; fail=1; }
  CLAUDE_PROJECT_DIR="$GW" t deny Agent prompt $'DELIVERABLE: x\nTASK: T-9'
  CLAUDE_PROJECT_DIR="$GW" t deny Edit file_path "$GM/pm/ledger.jsonl"
  CLAUDE_PROJECT_DIR="$GW" t deny Write file_path "$GW/pm/STATUS.md"
  CLAUDE_PROJECT_DIR="$GW" t deny Edit file_path "$GW/pm/stages/03b/LEDGER.md"
  [ ! -e "$GW/pm" ] || { echo "FAIL the hook created pm/ in the worktree"; fail=1; }
  # A5: a submodule (.git file naming .git/modules/) inside that checkout is not a worktree:
  # the hook stays silent there even though rk finds $GM's ledger through the parent folders.
  # Without the stop at the submodule (own_git) these two come out as deny, and the test fails.
  mkdir -p "$GM/sub"; printf 'gitdir: ../.git/modules/sub\n' > "$GM/sub/.git"
  ( cd "$GM/sub" && python3 -I "$RK" list --limit 1 >/dev/null ) ||
    { echo "FAIL submodule setup: rk cannot see the parent ledger (the test would prove nothing)"; fail=1; }
  CLAUDE_PROJECT_DIR="$GM/sub" t none Agent prompt $'DELIVERABLE: x\nTASK: T-9'
  CLAUDE_PROJECT_DIR="$GM/sub" t none Edit file_path "$GM/pm/ledger.jsonl"
fi

# CLAUDE_PROJECT_DIR unset: the payload's cwd is the root
got="$(env -u CLAUDE_PROJECT_DIR "$BASH" -c "jq -n --arg c '$R' '{tool_name:\"Agent\",tool_input:{prompt:\"DELIVERABLE: x\"},cwd:\$c}' | '$BASH' '$G'" |
  jq -r '.hookSpecificOutput.permissionDecision // empty')"
[ "$got" = deny ] || { echo "FAIL cwd fallback: got=${got:-none}"; fail=1; }

# sid: the event a passing brief writes carries the session id; the hook's env may lack
# CLAUDE_CODE_SESSION_ID, then the input's session_id is used; an env value wins over it
S="$(mktemp -d)"; mkdir -p "$S/pm" && new_ledger "$S"
python3 -I "$RK" add task "sid one" --note n --desc d --repo "$S" >/dev/null
python3 -I "$RK" add task "sid two" --note n --desc d --repo "$S" >/dev/null
jq -n '{tool_name:"Agent",tool_input:{prompt:"DELIVERABLE: x\nTASK: T-1"},session_id:"sess-from-json",cwd:"/nowhere"}' |
  env -u CLAUDE_CODE_SESSION_ID CLAUDE_PROJECT_DIR="$S" "$BASH" "$G" >/dev/null
grep -rq 'sess-from-json' "$S/pm/ledger" || { echo "FAIL hook event lacks sid from the input's session_id"; fail=1; }
jq -n '{tool_name:"Agent",tool_input:{prompt:"DELIVERABLE: x\nTASK: T-2"},session_id:"sess-from-json-2",cwd:"/nowhere"}' |
  CLAUDE_CODE_SESSION_ID=sess-from-env CLAUDE_PROJECT_DIR="$S" "$BASH" "$G" >/dev/null
grep -rq 'sess-from-env' "$S/pm/ledger" && ! grep -rq 'sess-from-json-2' "$S/pm/ledger" ||
  { echo "FAIL env session id does not win over the input's"; fail=1; }

# T-197: a file name Claude Code refuses a subagent to Write (REPORT*/SUMMARY*/
# FINDINGS*/ANALYSIS*.md, any case) in any Agent/SendMessage text: deny unless it exists
t deny Agent prompt 'look up X, write it to out/report.md'
t deny Agent prompt 'Full report -> write to `/tmp/x/SUMMARY-x.md`.'
t deny SendMessage message 'put it in "Findings.md"'
[ "$(sub Agent prompt 'write analysis.MD')" = deny ] ||
  { echo "FAIL subagent brief naming analysis.MD not denied"; fail=1; }
mkdir -p "$R/out" && : > "$R/out/REPORT.md"
t none Agent prompt 'read out/REPORT.md and fix it'
t none Agent prompt "read $R/out/REPORT.md"
t none Agent prompt 'write to pm/logs/exp1-r1.md, my-report.md or report.txt'
t none Agent prompt 'never name a file REPORT*, SUMMARY*, FINDINGS* or ANALYSIS*.md'
case "$(reason Agent prompt 'write report.md')" in
  "report.md: Claude Code refuses"*"<name>-r<round>.md"*"Bash"*) ;;
  *) echo "FAIL report-name reason text"; fail=1;; esac
# hunt finding 9: markdown emphasis around a name is no glob (it slipped through); a glob
# inside the emphasis still names no file; a name given only to forbid it is still denied,
# and the deny text says the brief need not name it at all
t deny Agent prompt 'Look up the Python 3.9 release date. Output file: **notes/SUMMARY.md**'
t deny Agent prompt 'Output file: __notes/REPORT-x.md__.'; t deny SendMessage message 'write *analysis.md*, then stop'
t none Agent prompt 'never name a file **REPORT*.md** or *SUMMARY*.md*'; t none Agent prompt 'keep _summary.md and _report_ apart'
l1='Look up the Python 3.9 release date. Write the answer to notes/py39.md (never to SUMMARY.md, Claude Code refuses that name).'
t deny Agent prompt "$l1"
case "$(reason Agent prompt "$l1")" in *"or do not name the file at all"*) ;;
  *) echo "FAIL report-name reason lacks: or do not name the file at all"; fail=1;; esac

# repo without a ledger: the hook does nothing
CLAUDE_PROJECT_DIR="$(mktemp -d)"
deny_cases none
t none Agent prompt 'write it to out/report.md'

# R5 / R6 (D-297, D-537): rk missing (no RK_BIN file, no rk on PATH, none in ~/.local/bin).
# Every edit is refused, and its reason ends with the install line; a team brief is refused
# (rk brief-check cannot run) with the install line where a ledger is (a linked worktree
# finds the main checkout's ledger without rk); a chat message passes
I7='[research-kit] rk is not installed: ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address), then start a new session. Or, if the user would rather go without rk, they turn research-kit off: run "claude plugin disable research-kit@research-kit" (or turn it off in /plugin). Until then team briefs are refused and the start block and decision pointers are off.'
NOHOME="$(mktemp -d)"; NORKPATH=""; oifs=$IFS; IFS=:
for d in $PATH; do [ -x "$d/rk" ] || NORKPATH="${NORKPATH:+$NORKPATH:}$d"; done; IFS=$oifs
# 0.3.2 (D-421): no rk at all (no RK_HOOK_BIN either): the launcher refuses on its own
(
  unset RK_HOOK_BIN
  export RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NORKPATH" CLAUDE_PROJECT_DIR="$R"
  deny_cases deny
  t deny Agent prompt $'You are sr1\nDELIVERABLE: x\nTASK: T-1'
  t none Agent prompt 'look up one fact, no brief'
  t deny Edit file_path "$R/pm/README.md"
  for c in "Edit|$R/pm/ledger.jsonl" "Write|$R/pm/inbox.jsonl" "Edit|$R/pm/stages/03b/LEDGER.md"; do
    r="$(reason "${c%%|*}" file_path "${c#*|}")"
    case "$r" in *" $I7") ;; *) echo "FAIL missing-rk ${c#*|}: reason does not end with the install line: $r"; fail=1;; esac
  done
  r="$(reason Agent prompt $'DELIVERABLE: x\nTASK: T-1')"
  case "$r" in *"rk brief-check"*"$I7"*) ;; *) echo "FAIL missing-rk brief: $r"; fail=1;; esac
  W3="$(mktemp -d)"; printf 'gitdir: %s/.git/worktrees/wt\n' "$M" > "$W3/.git"
  CLAUDE_PROJECT_DIR="$W3" t deny Edit file_path "$M/pm/ledger.jsonl"
  CLAUDE_PROJECT_DIR="$W3" t deny Agent prompt $'DELIVERABLE: x\nTASK: T-1'
  # crit1 m3: an RK_BIN that is a file but cannot run counts as missing
  NX="$(mktemp -d)/rk"; printf '{}\n' > "$NX"
  r="$(export RK_BIN="$NX"; reason Agent prompt $'DELIVERABLE: x\nTASK: T-1')"
  case "$r" in *"rk brief-check"*"$I7"*) ;; *) echo "FAIL not-executable RK_BIN brief: $r"; fail=1;; esac
  exit "$fail"
) || fail=1
# crit1 m1: a hung rk: the brief check fails closed within its bound and says what to
# do; the slow rk is ended. DB-174: rk is installed, only slow:
# the reason never says it is not installed
HB="$(mktemp -d)"; printf '#!/bin/sh\necho $$ > "%s/pid"\nexec sleep 60\n' "$HB" > "$HB/rk$X"; runnable "$HB/rk$X"
r="$(export REAL_LIMITS=1 RK_BIN="$HB/rk$X" RK_LIMIT=1 CLAUDE_PROJECT_DIR="$R"; reason Agent prompt $'DELIVERABLE: x\nTASK: T-1')"
case "$r" in "A team brief is checked by rk brief-check; rk did not answer in time, so the brief is refused; "*"Check that \"$HB/rk$X\" --version answers"*) ;;
  *) echo "FAIL hung-rk brief reason: $r"; fail=1;; esac
case "$r" in *"not installed"*) echo "FAIL hung-rk brief says rk is not installed: $r"; fail=1;; esac
pid="$(cat "$HB/pid" 2>/dev/null)"
[ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && { echo "FAIL hung-rk brief: rk still runs"; fail=1; kill "$pid"; }
# rk on PATH: the reason names plain "rk", no path
RP="$(mktemp -d)"; cp "$RK_BIN" "$RP/rk$X"
case "$(export RK_BIN="$RP/rk$X" PATH="$(unixy "$RP"):$PATH" CLAUDE_PROJECT_DIR="$R"; reason Edit file_path "$R/pm/ledger.jsonl")" in
  *'ledger tool: rk <add|'*'(rk doctor)'*) ;; *) echo "FAIL rk on PATH: reason does not name plain rk"; fail=1;; esac

# 0.3.2 W8 (crit14 B m2): parity with the hook's brief check: the file `rk task-brief` writes
# passes the guard sent by Agent and by SendMessage; a copy whose TASK line names a missing
# task (T-9999) is denied (the control: the same text, so the denial is the TASK line's)
export CLAUDE_PROJECT_DIR="$R"  # the sections above left it on a folder without a ledger
TBT="$(python3 -I "$RK" add task "briefed" --owner sr5 --note "DELIVERABLE: x NOT IN SCOPE: y" --desc d --repo "$R" | grep -o 'T-[0-9]*' | head -n 1)"
tbout="$(RK_HARNESS=claude-code python3 -I "$RK" task-brief "$TBT" --to sr5 --repo "$R")" ||
  { echo "FAIL rk task-brief $TBT: $tbout"; fail=1; }
tbfile="$(printf '%s\n' "$tbout" | tail -n 1)"  # T-422: the path alone, last
[ -f "$tbfile" ] || { echo "FAIL task-brief wrote no file: $tbout"; fail=1; }
tbtext="$(cat "$tbfile")"
tbbad="${tbtext/TASK: $TBT/TASK: T-9999}"
[ "$tbbad" != "$tbtext" ] || { echo "FAIL task-brief text has no TASK: $TBT line"; fail=1; }
tj none Agent "$(jq -n --arg v "$tbtext" '{prompt:$v}')"
tj none SendMessage "$(jq -n --arg v "$tbtext" '{message:$v}')"
tj deny Agent "$(jq -n --arg v "$tbbad" '{prompt:$v}')"
tj deny SendMessage "$(jq -n --arg v "$tbbad" '{message:$v}')"

# ---- no commit that holds only pm/ledger.jsonl ------------------------------------
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_AUTHOR_NAME=pat GIT_AUTHOR_EMAIL=pat@example.invalid
export GIT_COMMITTER_NAME=pat GIT_COMMITTER_EMAIL=pat@example.invalid
C="$(mktemp -d)"; B="$C/base"
mkdir -p "$B/pm" "$B/sub"; cp "$R/pm/ledger.jsonl" "$B/pm/ledger.jsonl"
for f in a.txt b.txt sub/c.txt; do echo 1 > "$B/$f"; done
echo '*.log' > "$B/.gitignore"
git -C "$B" init -q; git -C "$B" add -A; git -C "$B" commit -qm base
# rp <name> <file>...: a copy of the base repo with these files changed (or new)
rp() { local d="$C/$1" f; shift; cp -R "$B" "$d"; for f in "$@"; do echo >> "$d/$f"; done; }
rp clean; rp led pm/ledger.jsonl; rp both pm/ledger.jsonl a.txt; rp new pm/ledger.jsonl n.txt
rp staged pm/ledger.jsonl; git -C "$C/staged" add -A
rp stagedboth pm/ledger.jsonl a.txt; git -C "$C/stagedboth" add -A
rp stagedplus pm/ledger.jsonl a.txt; git -C "$C/stagedplus" add pm/ledger.jsonl
rp merge; git -C "$C/merge" checkout -q -b side; echo 2 > "$C/merge/b.txt"
git -C "$C/merge" commit -qam side; git -C "$C/merge" checkout -q -
git -C "$C/merge" merge -q --no-ff --no-commit side >/dev/null 2>&1
rp mergeled; git -C "$C/mergeled" checkout -q -b side; echo >> "$C/mergeled/pm/ledger.jsonl"
git -C "$C/mergeled" commit -qam side; git -C "$C/mergeled" checkout -q -
git -C "$C/mergeled" merge -q --no-ff --no-commit side >/dev/null 2>&1
mkdir -p "$C/fresh/pm"; cp "$B/pm/ledger.jsonl" "$C/fresh/pm/"; git -C "$C/fresh" init -q
rp local pm/ledger.jsonl; git -C "$C/local" rm -q --cached pm/ledger.jsonl
git -C "$C/local" commit -qm untrack; echo 'pm/' >> "$C/local/.git/info/exclude"
mkdir -p "$C/norepo/pm"; cp "$B/pm/ledger.jsonl" "$C/norepo/pm/"
# c <deny|none> <repo> <command>: the lead's command run in that repo
c() {
  local got
  got="$(jq -n --arg d "$C/$2" --arg v "$3" '{tool_name:"Bash",tool_input:{command:$v},cwd:$d}' |
    CLAUDE_PROJECT_DIR="$C/$2" "$BASH" "$G" |
    jq -r '.hookSpecificOutput | select(.permissionDecision) | "\(.permissionDecision) \(.permissionDecisionReason)"')"
  case "$1:$got" in
    none:) ;;
    deny:"deny "*"only the ledger (pm/ledger.jsonl, pm/ledger/)"*"next work commit"*) ;;
    *) echo "FAIL want=$1 got=${got:-none} in $2: $3"; fail=1;;
  esac
}
# what is staged
c deny staged 'git commit -m x'
c deny staged 'git commit'
c deny staged 'git commit -qsm "pm/x a.txt"'
c deny staged 'git commit --message "log" --author "p <p>" --no-verify'
c deny staged 'git commit -F /tmp/msg'
c deny staged 'git commit --fixup HEAD'
c deny staged $'git commit -m "$(cat <<\'EOF\'\nlog a decision\nEOF\n)"'
c deny staged 'git status --short && git commit -m x && git push'
c deny staged "cat > /tmp/exp-msg <<'EOF'
text
EOF
git commit -F /tmp/exp-msg"
c deny clean "git -C $C/staged commit -m x"
c deny clean "cd $C/staged && git commit -m x"
c deny stagedplus 'git commit -m x'
for h in codex opencode; do  # Vibe: test_vibe_hook.py
  export RK_HARNESS="$h"
  c deny staged 'git commit -m x'; c none stagedboth 'git commit -m x'
  unset RK_HARNESS
done
# -a, a path, a git add before it on the line
c deny led 'git commit -am x'
c deny led 'git commit --all -m x'
c deny led 'git commit -m x pm/ledger.jsonl'
c deny led 'git commit -m x -- pm'
c deny led 'cd sub && git commit -m x ../pm/ledger.jsonl'
c deny led 'git add pm/ledger.jsonl && git commit -m x'
c deny led 'git add -A && git commit -m x'
c deny led 'git add . && git commit -m x'
c deny led 'git add -u; git commit -m x'
c deny led 'git add pm; git commit -m x'
c deny both 'git add pm/ledger.jsonl && git commit -m x'
c deny both 'git commit -m x pm/ledger.jsonl'
c deny both 'git commit --only pm/ledger.jsonl -m x'
c deny stagedboth 'git commit -m x -- pm/ledger.jsonl'
c deny new 'git add -u && git commit -m x'
c deny new 'git commit -am x'
c deny fresh 'git add pm/ledger.jsonl && git commit -m first'
# the second commit of a line, and an rk command that changes the ledger before it
c deny both 'git add a.txt && git commit -m a && git add pm/ledger.jsonl && git commit -m log'
c deny both 'git commit -m a a.txt && git commit -am log'
c deny clean 'rk add decision t --owner user --desc d && git add pm/ledger.jsonl && git commit -m log'
c deny clean 'rk close T-1 --note n --desc d && git commit -am log'
c deny clean 'rk close T-1 --note n --desc d | tail -1; git commit -m log pm/ledger.jsonl'
c deny clean 'rk trail --settle abc1=none && git commit -am log'
c deny clean 'rk stage-result S-1 --file d.md && git commit -am log'
c deny staged 'rk search x; rk trail; git commit -m log'
c deny clean 'rk pin D-1 && git commit -am log'
for x in doctor list 'show T-1' 'find x' story; do  # they write no ledger, and nothing goes in
  c none clean "rk $x && git commit -am log"; c deny led "rk $x && git commit -am log"
done
# passed: other files go with it
c none led 'F=pm/ledger.jsonl; git commit -m "T-7: x" -- "$F"'  # a path it cannot read: no opinion
c none stagedboth 'git commit -m x'
c none both 'git commit -am x'
c none both 'git add -A && git commit -m x'
c none both 'git add a.txt pm/ledger.jsonl && git commit -m x'
c none new 'git add -A && git commit -m x'
c none new 'git add n.txt pm/ledger.jsonl && git commit -m x'
c none stagedplus 'git commit -m x -a'
c none stagedplus 'git commit -m x --include a.txt'
c none both 'git add a.txt && git commit -m pm/ledger.jsonl'
c none both 'rk close T-1 --note n --desc d && git add a.txt pm/ledger.jsonl && git commit -m x'
# passed: the ledger does not go in at all, or nothing does
c none clean 'git commit -m x'
c none led 'git commit -m x'
c none stagedboth 'git commit -m x a.txt'
c none clean 'git commit --allow-empty -m x'
# passed: an amend, a merge in progress, a run that commits nothing
c none staged 'git commit --amend --no-edit'
c none staged 'git commit --am -m x'
c none mergeled 'git commit --no-edit'
c none merge 'git add pm/ledger.jsonl && git commit --no-edit'
c none staged 'git commit --dry-run'
c none staged 'git commit -p -m x'
# passed: an earlier command may add files, or git cannot say
c none clean 'git merge --no-ff --no-commit side && git add pm/ledger.jsonl && git commit -m m'
c none staged './stage.sh && git commit -m x'
c none staged 'echo 2 > a.txt && git add a.txt && git commit -m x'
c none staged 'env > a.txt && git add a.txt && git commit -m x'  # env without a command
c none led '> new.py && git add -A && git commit -m x'  # as with touch new.py
c deny led '> /tmp/x; git add -A && git commit -m x'
c none staged 'git mv a.txt d.txt && git commit -m x'
c none clean 'rk stage-open S-1 && git add -A && git commit -m x'
c none clean 'rk add stage software-x --open --desc d && git add -A && git commit -m x'
c none led 'git add -f x.log pm/ledger.jsonl && git commit -m x'
c none led 'git add "$F" pm/ledger.jsonl && git commit -m x'
c none staged 'cd "$D" && git commit -m x'
c none norepo 'git commit -am x'
c none local 'rk close T-1 --note n --desc d && git commit -am x'
c none staged 'echo git commit -m x'
# passed: options, variables and config the guard does not know may bring files in
c none led 'git add --chmod=+x a.txt pm/ledger.jsonl && git commit -m x'
c none led 'git add --renormalize . && git commit -m x'
c none led 'git add --frobnicate pm/ledger.jsonl && git commit -m x'
c none staged 'git commit --frobnicate -m x'
c none staged 'GIT_INDEX_FILE=/tmp/other git commit -m x'
c none staged 'env GIT_INDEX_FILE=/tmp/other git commit -m x'
c none staged "GIT_DIR=$C/both/.git; git commit -am x"
c none led "export GIT_DIR=$C/both/.git GIT_WORK_TREE=$C/both; git commit -am x"
c none led "git -c core.worktree=$C/both commit -am x"
c none led 'git diff --output=p.diff && git add -A && git commit -m x'
# a file staged and changed again goes into the first commit and, with -a, the second
rp twice pm/ledger.jsonl a.txt; git -C "$C/twice" add a.txt; echo >> "$C/twice/a.txt"
c none twice 'git commit -m one && git commit -am two'
# the ones it does know are still judged
c deny led 'git add -Av && git commit -m x'
c deny led 'git add --verbose --ignore-errors . && git commit -m x'
c deny led 'git add --update && git commit -qnm x'
c deny led 'export LANG=C; git commit -am x'
c deny led 'git -c user.name=p --no-pager commit -am x'
c deny staged 'git commit --signoff --quiet --allow-empty --no-edit -m x'
# passed: the ledger leaves git (the step before rk sync --pm local)
rp untrack; git -C "$C/untrack" rm -q --cached pm/ledger.jsonl
c none untrack 'git commit -m "pm is local"'
# passed: a cherry-pick, revert, rebase or am that stopped and is being finished
O="$C/ops"; cp -R "$B" "$O"; M="$(git -C "$O" rev-parse --abbrev-ref HEAD)"
git -C "$O" checkout -q -b side; echo x >> "$O/pm/ledger.jsonl"; git -C "$O" commit -qam side
git -C "$O" checkout -q "$M"
for l in y z; do echo $l >> "$O/pm/ledger.jsonl"; git -C "$O" commit -qam "main $l"; done
op() { # op <name> <git words>...: a copy of ops where that git command stopped
  local n="$1"; shift; cp -R "$O" "$C/$n"; git -C "$C/$n" "$@" >/dev/null 2>&1
  echo done >> "$C/$n/pm/ledger.jsonl"
  c none "$n" 'git add pm/ledger.jsonl && git commit --no-edit'
}
op pick cherry-pick side; op revert revert --no-edit HEAD~1
op rebase rebase "$M" side; op rebaseapply rebase --apply "$M" side
op rebaseexec rebase --exec false HEAD~1
git -C "$O" format-patch -1 side --stdout > "$C/side.patch"; op am am "$C/side.patch"
cp -R "$O" "$C/noop"; echo more >> "$C/noop/pm/ledger.jsonl"  # the control: none of them
c deny noop 'git add pm/ledger.jsonl && git commit --no-edit'
# the weekly files are the ledger too: alone refused, with work passed, only deletions pass
week() { local f; for f in "$@"; do mkdir -p "$C/weeks/pm/ledger/2026"; echo >> "$C/weeks/pm/ledger/2026/$f"; done; }
cp -R "$B" "$C/weeks"; week 12-W51-ledger.jsonl 12-W52-ledger.jsonl
git -C "$C/weeks" add -A; git -C "$C/weeks" commit -qm weeks
wk() { cp -R "$C/weeks" "$C/$1"; }  # a copy to change
wk three; for f in pm/ledger.jsonl pm/ledger/2026/12-W51-ledger.jsonl pm/ledger/2026/12-W52-ledger.jsonl; do echo >> "$C/three/$f"; done
c deny three 'git commit -am x'
c deny three 'git add pm && git commit -m x'
wk newweek; echo >> "$C/newweek/pm/ledger/2026/12-W53-ledger.jsonl"
c deny newweek 'git add pm/ledger && git commit -m x'
c none newweek 'git commit -am x'
wk work; echo >> "$C/work/pm/ledger/2026/12-W52-ledger.jsonl"; echo >> "$C/work/a.txt"
c none work 'git commit -am x'
c deny work 'git add pm/ledger && git commit -m x'
wk lost; git -C "$C/lost" rm -q pm/ledger.jsonl; git -C "$C/lost" commit -qm lost
echo >> "$C/lost/pm/ledger/2026/12-W52-ledger.jsonl"; c deny lost 'git commit -am x'
wk gone; git -C "$C/gone" rm -rq --cached pm/ledger
c none gone 'git commit -m x'
wk logged
c deny logged 'rk add decision t --owner user --desc d && git commit -am log'
c deny logged 'rk close T-1 --note n --desc d && git add pm && git commit -m log'
wk loggedwork; echo >> "$C/loggedwork/a.txt"
c none loggedwork 'rk close T-1 --note n --desc d && git add a.txt pm && git commit -m x'
# rk's limits for a slow git show in how often it asks for the status: that is counted, not
# timed, since a slow machine asks less often, never more
SG="$(mktemp -d)"
printf '#!/bin/sh\ncase "$*" in *" status "*) echo x >> "%s"; sleep "$NAP";; esac\nexec "%s" "$@"\n' \
  "$SG/asked" "$(command -v git)" > "$SG/git$X"
runnable "$SG/git$X"
asked() { # asked <at most> <seconds a status sleeps first> <repo> <command>, which passes
  local n
  : > "$SG/asked"
  (export NAP="$2"; PATH="$(unixy "$SG"):$PATH"; c none "$3" "$4"; exit "$fail") || fail=1
  n=$(($(wc -l < "$SG/asked")))
  [ "$n" -le "$1" ] || { echo "FAIL git status ran $n times, want at most $1: $4"; fail=1; }
}
asked 9 0 both 'git add a.txt; git commit -m x'
[ -s "$SG/asked" ] || { echo "FAIL the calls of git status are not counted"; fail=1; }
# a git that is slow is asked once, not once per git add: 2.5 s are over the 2 s of one call
# and under the 3 s of a line, so this row sees the first limit alone
REAL_LIMITS=1 asked 1 2.5 both 'git add a.txt; git add b.txt; git add sub; git add pm; git commit -m x'
# one time budget for the check of a line: a git just under the limit of one call, five adds
REAL_LIMITS=1 asked 2 1.5 both 'git add a.txt; git add b.txt; git add sub; git add a.txt; git add pm; git commit -m x'
# the refusal names the way out for a pull that stops over the open ledger
case "$(jq -n --arg d "$C/staged" '{tool_name:"Bash",tool_input:{command:"git commit -m x"},cwd:$d}' |
  CLAUDE_PROJECT_DIR="$C/staged" "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')" in
  *"git pull"*"--autostash"*) ;; *) echo "FAIL the refusal names no way out for a pull"; fail=1;; esac

# ---- a commit that names no task passes with a hint (T-502, D-645) ----------------
HINT='this commit names no task: rk trail --settle <hash>=T-<n>|none'
rp plain a.txt; rp onbranch a.txt; git -C "$C/onbranch" checkout -q -b t/T-7
rp onfix a.txt; git -C "$C/onfix" checkout -q -b t/T-7-fix
rp onother a.txt; git -C "$C/onother" checkout -q -b t/T-7x
mkdir -p "$C/noledger"; git -C "$C/noledger" init -q; echo 1 > "$C/noledger/a.txt"
# h <hint|none> <repo> <command> [<jq filter for the input>]: the context the call gets
h() {
  local got want=""
  [ "$1" = hint ] && want="$HINT"
  got="$(jq -n --arg d "$C/$2" --arg v "$3" \
    '{tool_name:"Bash",tool_input:{command:$v},cwd:$d}'"${4:+ | $4}" |
    CLAUDE_PROJECT_DIR="$C/$2" "$BASH" "$G" |
    jq -r '.hookSpecificOutput.additionalContext // empty')"
  [ "$got" = "$want" ] || { echo "FAIL want=$1 got=${got:-none} in $2: $3"; fail=1; }
}
# a hint: no id in the first line, no list Ledger:, no task branch
h hint plain 'git commit -am x'
h hint plain 'git add -A && git commit -m "fix the typo"'
h hint plain 'git commit -a --message="fix the typo"'
h hint plain 'git commit -am x -m "more about T-7"'  # an id in the body does not count
h hint plain 'git commit -am "T-7x y"'
h hint plain 'git commit -am "X-T-7 y"'
h hint plain $'git commit -am "x\n\nTask: T-7 and more"'
h hint plain $'git commit -am "x\n\nLedger:\n  - T-7\n  - and more"'
h hint plain $'git commit -am "$(cat <<\'EOF\'\nfix the typo\n\nmore about T-7\nEOF\n)"'
h hint plain $'git commit -aF - <<\'EOF\'\nfix the typo\nEOF'
h hint plain './test.sh && git commit -am x'  # the ledger check has no opinion there
h hint plain 'cd sub && git commit -am x'
h hint clean "git -C $C/plain commit -am x"
h hint onother 'git commit -am x'
RK_HARNESS=opencode h hint plain 'git commit -am x'
h hint plain 'F=a.txt; git commit -m x -- "$F"'  # a path the shell changes: the message is plain
h hint plain 'git branch -c copy && git commit -am x'
# silence: one of the three names the task, or says that none is needed
h none plain 'git commit -am "T-7: x"'
h none plain 'git commit -am "T-7, T-8: x"'
h none plain 'git commit -am "fix T-7-fix"'
h none plain $'git commit -am "x\n\nTask: T-7"'
h none plain 'git commit -am x -m "Task: none"'
h none plain $'git commit -am "x\n\nLedger:\n  - DB-7"'
h none plain 'git commit -am x -m "Ledger: none"'
h none plain 'git commit -am x --trailer Ledger=T-7'
h none plain 'git commit -am x --trailer "Task: T-7"'
h none plain $'git commit -am "$(cat <<\'EOF\'\nx\n\nTask: none\nEOF\n)"'
h none plain $'git commit -am "$(cat <<\'EOF\'\nT-7: x\nEOF\n)"'
h none plain $'git commit -aF - <<\'EOF\'\nT-7: x\nEOF'
h none onbranch 'git commit -am x'
h none onfix 'git commit -am x'
h none plain 'git switch -c t/T-7 && git commit -am x'
h none plain 'git branch -m t/T-7 && git commit -am x'
h none plain 'F=a.txt; git commit -m "T-7: x" -- "$F"'
# silence: the message is not on the line, or no new commit is made
h none plain 'git commit -a'
h none plain 'git commit -aF msg.txt'
h none plain 'git commit -am "$MSG"'
h none plain 'git commit --amend -m x'
h none plain 'git commit --amend --no-edit'
h none plain 'git commit -a --fixup HEAD'
h none plain 'git commit --dry-run -m x'
h none plain 'echo git commit -m x'
h none plain 'git log -1'
# silence: a teammate (its commit is refused), no ledger, a refused commit
h none plain 'git commit -am x' '.agent_id = "a1"'
h none noledger 'git add -A && git commit -m x'
h none staged 'git commit -m x'
h none plain "git -C $C/noledger commit -am x"  # the ledger of the repo that gets the commit
# trailers, a here-string, and text that the shell leaves alone although it holds a $
h hint plain 'git commit -am x --trailer "Refs: T-7"'
h none plain 'git commit -am x --trailer Task=T-7'
h hint plain 'git commit -aF - <<< "fix the typo"'
h none plain 'git commit -aF - <<< "T-7: x"'
h hint plain $'git commit -am "$(cat <<\'EOF\'\ncosts $5, `rk` too\nEOF\n)"'
# silence: the shell still changes the message, or its text is not kept
h none plain $'git commit -am "$(cat <<EOF\n$ID: x\nEOF\n)"'
h none plain $'git commit -aF - <<-EOF\n\tx\n\n\tTask: T-7\n\tEOF'
h none plain 'git commit -am "$(cat msg.txt)"'
h none plain 'git commit -am "fix $(make-message)"'
h none plain $'git commit -am "${MSG}" && echo "$(cat <<\'EOF\'\nx\nEOF\n)"'
h none plain "git commit -am \$'x\\n\\nTask: none'"
h none plain 'git commit -a --squash HEAD -m x'
h none plain 'echo y | xargs git commit -am x'
h hint plain 'git checkout -- b.txt && git commit -am x'  # the branch stays
h none plain 'git commit -am " "'  # git gives this one up
h none merge 'git commit -m x'  # a merge that is being finished
h none plain 'cd "$D" && git commit -am x'
# a repo without a commit, and a worktree whose pm/ is only in the main checkout
for b in main t/T-7; do
  U="$C/unborn-${b##*/}"; mkdir -p "$U/pm"; cp "$B/pm/ledger.jsonl" "$U/pm/"; echo 1 > "$U/a.txt"
  git -C "$U" init -q; git -C "$U" symbolic-ref HEAD "refs/heads/$b"
  git -C "$C/local" worktree add -q "$C/wt-${b##*/}" -b "${b/main/other}"; echo >> "$C/wt-${b##*/}/a.txt"
done
[ ! -e "$C/wt-main/pm" ] || { echo "FAIL the worktree has a pm/ of its own"; fail=1; }
h hint unborn-main 'git add -A && git commit -m x'; h none unborn-T-7 'git add -A && git commit -m x'
h hint wt-main 'git commit -am x'; h none wt-T-7 'git commit -am x'
# the hint and the ledger check ask git once where the repo is, and a commit that names its
# task costs the hint no question
CG="$(mktemp -d)"
printf '#!/bin/sh\necho "$*" >> "%s/calls"\nexec "%s" "$@"\n' "$CG" "$(command -v git)" > "$CG/git$X"; runnable "$CG/git$X"
asked() { # asked <number> <command> <hint|none>: how often it asks git where the repo is
  : > "$CG/calls"; (PATH="$(unixy "$CG"):$PATH"; h "$3" plain "$2"; exit "$fail") || fail=1
  [ "$(grep -c rev-parse "$CG/calls")" = "$1" ] || { echo "FAIL want $1 rev-parse: $2: $(cat "$CG/calls")"; fail=1; }
}
asked 1 'git commit -am x' hint; asked 1 'git add a.txt && git commit -m x && git commit -am y' hint
asked 0 './test.sh && git commit -am "T-7: x"' none
# the ledger is changed already: git is not asked which ledger files it tracks (crit87 3)
: > "$CG/calls"
(PATH="$(unixy "$CG"):$PATH"; c deny led 'rk close T-1 --note n --desc d && git add pm && git commit -am log'; exit "$fail") || fail=1
[ "$(grep -c ls-files "$CG/calls")" = 0 ] || { echo "FAIL ls-files with a changed ledger: $(cat "$CG/calls")"; fail=1; }

# ---- a plain git commit where rk makes the commit (D-774) -------------------------
policy() { printf '## Project appendix\n\nGit policy: %s commits\n' "$2" > "$C/$1/AGENTS.md"; }
K="$C/kit"; mkdir -p "$K/sub"; cp -R "$R/pm" "$K/pm"; echo 1 > "$K/a.txt"; echo 1 > "$K/sub/c.txt"
policy kit orchestrator; git -C "$K" init -q; git -C "$K" add -A; git -C "$K" commit -qm base
git -C "$K" worktree add -q "$C/kitwt" -b t/T-1
cp -R "$K" "$C/kitinteg"; policy kitinteg integrator
cp -R "$K" "$C/kituser"; policy kituser user
cp -R "$K" "$C/kitnone"; echo x > "$C/kitnone/AGENTS.md"
mkdir -p "$C/kitold/pm"; echo '{}' > "$C/kitold/pm/ledger.jsonl"; policy kitold orchestrator
git -C "$C/kitold" init -q; echo 1 > "$C/kitold/a.txt"
# k <repo> <none|text the refusal holds> <command> [<jq filter for the input>]
k() {
  local got
  got="$(jq -n --arg d "$C/$1" --arg v "$3" \
    '{tool_name:"Bash",tool_input:{command:$v},cwd:$d}'"${4:+ | $4}" |
    CLAUDE_PROJECT_DIR="$C/$1" "$BASH" "$G" |
    jq -r '.hookSpecificOutput | select(.permissionDecision) | "\(.permissionDecision) \(.permissionDecisionReason)"')"
  case "$2:$got" in
    none:) ;;
    none:*) echo "FAIL want=none got=$got in $1: $3"; fail=1;;
    *:"deny "*"$2"*) ;;
    *) echo "FAIL want=$2 got=${got:-none} in $1: $3"; fail=1;;
  esac
}
# refused, with the right line as far as the line shows it
k kit "\`git add -u\`. Then: \`rk commit <entries> --title 'The plot has a legend'\`." 'git commit -am "The plot has a legend"'
k kit "\`git add <files>\`. Then: \`rk commit T-1 D-2 --title 'fix it'\`." 'git commit -m "T-1, D-2: fix it"'
k kit "rk commit <entries> --title 'UTF-8 names stay'" 'git commit -m "UTF-8 names stay"'
k kit "belongs to. Run: \`rk commit none --title typo -- a.txt sub/c.txt\`." 'git commit -m typo -m "Ledger: none" a.txt sub/c.txt'
k kit "belongs to. Run: \`rk commit <entries> --title x -- 'a b' -c\`." 'git commit -m x -- "a b" -c'
# the full stop of the sentence would make . into .., which holds more
k kit "\`rk commit <entries> --title x -- .\`" 'git commit -m x .'; k kit "\`git add -- .\`" 'git commit -i -m x .'
for c in 'git commit -m x "$F"' 'git commit -m x *.txt' 'git commit -m x :/a.txt'; do k kit "Run: \`rk commit <entries> --title x -- <files>\`." "$c"; done
k kit "\`git add -- a.txt\`. Then: \`rk commit <entries> --title x\`." 'git commit -i -m x a.txt'  # with all that is staged
k kit "rk commit T-1 --title x --body <file with the text below the title>\`." $'git commit -am "$(cat <<\'EOF\'\nx\n\nwhy\n\nLedger:\n  - T-1\nEOF\n)"'
NOTITLE='rk commit <entries> --title "<what improved, at most 72 characters>" --body <file'
for c in 'git commit' 'git commit -F msg.txt' 'git commit -m "$MSG"' 'git commit --fixup HEAD' 'git commit -p' \
  'git commit --frobnicate' 'git commit -am "$(cat msg.txt)"' 'git commit -t --amend' 'echo x | xargs git commit -m'; do
  k kit "$NOTITLE" "$c"
done
k kit '--title "<what improved' "git commit -m '$(printf 'x%.0s' $(seq 73))'"
for c in 'git commit -m --amend' 'git commit -m x -- --amend' './t.sh && git commit -m x' 'cd sub && git commit -m x' \
  'git -c user.name=p commit -m x' 'git merge --abort; git commit -m x' 'git status; git commit -m x && git push' \
  'git reset --hard && git commit -m x' 'git -C sub merge --no-commit side; git commit -m x' "git -c alias.ci=commit ci -m x"; do
  k kit "rk commit <entries> --title " "$c"; k kitinteg "rk commit <entries> --title " "$c"
done
k kitwt 'rk commit T-1 --title x`.' 'git commit -m x'  # its branch names the task
MAIN="$(git -C "$K" rev-parse --show-toplevel)"; TREE="$(git -C "$C/kitwt" rev-parse --show-toplevel)"
k kit "\`git -C $C/kitwt add <files>\`. Then: \`rk commit T-1 --title x -C $TREE\`." "git -C $C/kitwt commit -m x"
k kit "\`git -C $C/kitwt add -u\`. Then: \`rk commit T-1 --title x -C $TREE\`." "cd $C/kitwt && git commit -am x"
k kit "Run: \`rk commit <entries> --title x -C $K/sub -- c.txt\`." 'cd sub && git commit -m x c.txt'
k noledger "Run: \`rk commit <entries> --title x --repo $K -C $K/sub -- c.txt\`." "git -C $K/sub commit -m x c.txt"
k noledger "rk commit <entries> --title x --repo $K\`." "git -C $K commit -m x"
k noledger "rk commit T-1 --title x --repo $MAIN -C $TREE\`." "git -C $C/kitwt commit -m x"
for h in codex opencode; do export RK_HARNESS="$h"; k kit 'rk commit <entries>' 'git commit -m x'; unset RK_HARNESS; done
# a helper hears that the lead commits, and no line of its own
k kit 'a teammate does not commit' 'git commit -m x' '.agent_id = "a1"'
# a broken kind file changes nothing
cp -R "$K" "$C/kitbroken"; mkdir -p "$C/kitbroken/pm/kinds"; echo '<!-- rk:type x -->' > "$C/kitbroken/pm/kinds/x.md"
k kitbroken 'rk commit T-1 --title x' 'git commit -m "T-1: x"'
# allowed: git makes the commit, or none is made
for c in 'git commit --amend --no-edit' 'git commit --am -m x' 'git commit -m x --amend' 'git commit --dry-run' \
  'git commit --short' 'git commit --porcelain' 'git commit -h' 'echo git commit -m x' 'git log -1' \
  'git merge --no-ff --no-commit side && git add "pm/ledger*" && git commit -m x' 'git revert -n HEAD && git commit -m x' \
  'git pull --no-commit; git commit' "git -C $C/noledger commit -m x" 'cd "$D" && git commit -m x' \
  "rk commit T-1 --title x" "rk commit T-1 --title x -C $C/kitwt" "rk commit T-1 --title x -- a.txt 'a b'"; do
  k kit none "$c"
done
# in a git repo inside the project: the line that rk commit advises there
git init -q "$K/inner"; k kit/inner none "git commit -m 'x y' -- a.txt"; k kit none "cd $K/inner && git commit -m x"
# allowed: the user commits here, the ledger has not moved, git has begun it
k kituser none 'git commit -am x'; k kitnone none 'git commit -am x'; k kitold none 'git commit -am x'
for d in merge pick revert rebase rebaseapply rebaseexec am; do
  policy "$d" orchestrator; cp -R "$R/pm/ledger" "$C/$d/pm/"
  k "$d" none 'git commit --no-edit'
done
cp -R "$O" "$C/noneofthem"; policy noneofthem orchestrator; cp -R "$R/pm/ledger" "$C/noneofthem/pm/"
k noneofthem "$NOTITLE" 'git commit --no-edit'  # the control

[ -s "$HUNG" ] && echo "note:$(($(wc -c <"$HUNG"))) waits ran out, though ten times as long (test-patient.py)"
[ "$fail" = 0 ] && green=1 && echo "ledger guard tests ok"
exit "$fail"
