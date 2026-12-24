#!/bin/bash
# Self-check for the handoff hooks (rk hook start|pre-compact|post-compact|prompt through the
# launcher rk-hook.sh): ledger lines at session start and around a compaction.
# has / lacks <label> <needle> <text>. Prints FAIL lines, exits 1 on any.
# DB-297: every temp folder of this suite lies in $TOP. A green run removes exactly that folder,
# any other keeps it and prints its path. (macOS's mktemp -d ignores TMPDIR: name the place.)
# HOOKS, SCRIPTS, PLUGIN: the code under test; X, native, unixy, runnable: what differs
# on Windows (test_stand_in.py)
SH="$(python3 -I "$(dirname "$0")/../test_stand_in.py" sh)" && eval "$SH" || exit 1
TOP="$(mktemp -d)" && TOP="$(native "$TOP")" || exit 1
readonly TOP; green=""; export HUNG="$TOP/hung"  # PATIENT waits long until something hangs
# Windows, GitHub: programs start slowly: a time limit gets LATE more seconds. A hung rk gets HT
# seconds, which PATIENT makes ten times as long
LATE=0; HT=0.3; [ -z "$X${RK_NO_TIME_LIMITS:-}" ] || { LATE=15; HT=1.2; }
trap 'if [ -n "$green" ]; then rm -rf -- "$TOP"; else echo "test folder kept: $TOP"; fi' EXIT
mktemp() { command mktemp "$@" "$TOP/tmp.XXXXXXXXXX"; }
export CLAUDE_PLUGIN_ROOT="$PLUGIN"
RK="$SCRIPTS/rk.py"
# 0.3.2 (D-421): $SHIM/<0.3.1 wrapper name> runs the launcher with that wrapper's event
# (handoff-hook.sh pre|post|start: pre-compact|post-compact|start), so the rows keep their
# 0.3.1 calls; the rk under test runs the hook (RK_HOOK_BIN, N1), RK_BIN stays the inner rk.
# Both wait long for a slow git, ps or rk (PATIENT) until something hangs (HUNG); a row that lets
# a limit run out on purpose sets HUNG= (test-patient.py)
SHIM="$(mktemp -d)"
printf '#!/bin/bash\ncase "$1" in pre|post) set -- "$1-compact";; esac\nexec "$BASH" "%s" "$@"\n' "$HOOKS/rk-hook.sh" > "$SHIM/handoff-hook.sh"
for w in prompt-hook.sh:prompt guard-delete.sh:pre-tool ledger-guard.sh:pre-tool; do
  printf '#!/bin/bash\nexec "$BASH" "%s" %s\n' "$HOOKS/rk-hook.sh" "${w#*:}" > "$SHIM/${w%%:*}"
done
H="$SHIM/handoff-hook.sh"
export RK_HOOK_BIN="$(mktemp -d)/rk"
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$RK" > "$RK_HOOK_BIN"; chmod +x "$RK_HOOK_BIN"
export RK_INDEX_DIR="$(mktemp -d)"  # the hooks call recall: never the user's cache (crit1 F4)
export XDG_CACHE_HOME="$(mktemp -d)"  # R18 session state: never the user's ~/.cache
export CLAUDE_CONFIG_DIR="$(mktemp -d)"  # D-313: never the user's installed_plugins.json
export HOME="$(mktemp -d)"; export USERPROFILE="$HOME"  # Windows: the home folder
fail=0
exec </dev/null  # the start hook reads its input JSON from stdin: never wait on the caller's
unset CLAUDE_CODE_SESSION_ID RK_SESSION_ID CODEX_THREAD_ID OPENCODE_SESSION_ID VIBE_SESSION RK_VIBE_PID RK_HARNESS # hermetic: the runner's session must not claim (S-6 R2)
# R4: the hooks run the code under test through RK_BIN (I3), never an rk found on PATH
RK_BIN="$(mktemp -d)/rk$X"; export RK_BIN
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$RK" > "$RK_BIN"; runnable "$RK_BIN"
# R5: rk missing = no RK_BIN file, no rk on PATH, none in ~/.local/bin (0.3.2: no RK_HOOK_BIN)
NOHOME="$(mktemp -d)"; NORKPATH=""; oifs=$IFS; IFS=:
for d in $PATH; do [ -x "$d/rk" ] || NORKPATH="${NORKPATH:+$NORKPATH:}$d"; done; IFS=$oifs
missing() { (unset RK_HOOK_BIN; RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NORKPATH" "$BASH" "$@"); }
# "bash" below means the interpreter running this suite: /bin/bash <suite> tests the hook under 3.2
bash() { "$BASH" "$@"; }
# Windows: the hooks print a path with \ (in JSON \\), this suite names it with /: SA and SB
# are the needle and the text with / for each
slash() { SA="$2"; SB="$3"; [ -z "$X" ] || { SA="${SA//\\\\//}"; SA="${SA//\\//}"; SB="${SB//\\\\//}"; SB="${SB//\\//}"; }; }
has() { slash "$@"; case "$SB" in *"$SA"*) ;; *) echo "FAIL $1 lacks: $2"; fail=1;; esac; }
lacks() { slash "$@"; case "$SB" in *"$SA"*) echo "FAIL $1 has: $2"; fail=1;; esac; }
last() { slash "$@"; [ "$(printf '%s\n' "$SB" | tail -n 1)" = "$SA" ] || { echo "FAIL $1 last line is not: $2"; fail=1; }; }

# no ledger: unchanged behaviour, start prints nothing
export CLAUDE_PROJECT_DIR="$(mktemp -d)"
out="$(bash "$H" start)"; [ -z "$out" ] || { echo "FAIL start without ledger printed: $out"; fail=1; }
out="$(bash "$H" pre)"; lacks pre "Decisions and done work" "$out"; last pre "4. End with the single next step." "$out"
out="$(bash "$H" post)"; has post "[surviving-compaction]" "$out"; lacks post "Ledger tool" "$out"
# no pm/: the handoff lives in the folder the project names, found within 4 levels (S-6 R8)
mkdir -p "$CLAUDE_PROJECT_DIR/notes/s"; printf '# h\n' > "$CLAUDE_PROJECT_DIR/notes/s/handoff-2026-01-01.md"
out="$(bash "$H" post)"; has nopm-walk "Handoff file: $CLAUDE_PROJECT_DIR/notes/s/handoff-2026-01-01.md" "$out"

# ledger with T-1 open
R="$(mktemp -d)"
mkdir -p "$R/pm" && : > "$R/pm/ledger.jsonl"
python3 -I "$RK" add task "first job" --owner sr1 --note n --desc d --repo "$R" >/dev/null
export CLAUDE_PROJECT_DIR="$R"
out="$(bash "$H" start)"; has start "Ledger tool" "$out"; has start "$RK_BIN" "$out"; has start "T-1" "$out"
# the function line: pasteable as given, the rk I3 found, a function (a $RK variable does not word-split in zsh)
fl="$(printf '%s\n' "$out" | grep -m1 '^rk() ')"
[ "$fl" = "rk() { '$RK_BIN' \"\$@\"; }" ] || { echo "FAIL fn-line is not exactly the function: $fl"; fail=1; }
lacks fn-line "#" "$fl"   # nothing after "}": a trailing comment would swallow a joined command
[ "$(printf '%s\n' "$out" | head -n 1)" = "$fl" ] || { echo "FAIL fn-line is not the first line"; fail=1; }
[ "$(printf '%s\n' "$out" | grep -c '^rk() ')" = 1 ] || { echo "FAIL start: not exactly one function line"; fail=1; }
# the line joined to a command with ";" runs the command, in bash and zsh (the form the text tells)
[ -z "$X" ] || echo "left out: the function line in zsh (Git for Windows has none)"
for sh in bash $([ -n "$X" ] || echo zsh); do
  command -v $sh >/dev/null 2>&1 || { echo "FAIL $sh not installed"; fail=1; continue; }
  got="$(cd "$R" && $sh -c "$fl; rk list" 2>&1)"; rc=$?
  has "fn-line;$sh" "T-1" "$got"; [ "$rc" = 0 ] || { echo "FAIL fn-line; rk list in $sh: rc $rc"; fail=1; }
  got="$(cd "$R" && $sh -c "$fl; rk show T-99" 2>&1)"; rc=$?
  [ "$rc" != 0 ] || { echo "FAIL fn-line; rk show T-99 in $sh: rc 0 (command swallowed?)"; fail=1; }
done
# the explanation is its own comment line: no persistence claim, says how to join, zsh pitfall named
ex="$(printf '%s\n' "$out" | grep -m1 '^# \[research-kit\] Ledger tool')"
has expl 'a Bash call keeps no shell state' "$ex"; has expl 'joined to the command by ";"' "$ex"
has expl 'rk() {...}; rk list' "$ex"; has expl 'zsh does not word-split' "$ex"
lacks expl "defines" "$ex"
# real rk.py: doctor --start prints its kit line (never "usage:"); jq on PATH: no notice
has start-doctor "kit " "$out"; lacks start-doctor "usage:" "$out"
command -v jq >/dev/null 2>&1 && lacks start-jq "jq not found" "$out"
# DF-3 R7: a pending inbox item shows in the start block (rk list's merged stderr), else nothing
lacks start-inbox "inbox:" "$out"
printf '%s\n' '{"ts": "2026-11-27T10:00:00+01:00", "who": "user", "ev": "add", "id": "I-1", "f": {"type": "debt", "title": "t", "text": "x", "links": []}, "kit": "0.2.9"}' > "$R/pm/inbox.jsonl"
out="$(bash "$H" start)"; has start-inbox "inbox: 1 pending (rk inbox)" "$out"
: > "$R/pm/inbox.jsonl"  # nothing pending again for the cases below
out="$(bash "$H" start)"; lacks start-inbox-empty "inbox:" "$out"
out="$(bash "$H" post)"; has post "[surviving-compaction]" "$out"; has post "Decisions and done work" "$out"
has post "T-1" "$out"; has post "Ledger tool" "$out"
out="$(bash "$H" pre)"; has pre "Decisions and done work" "$out"; last pre "5. End with the single next step." "$out"
# P8: pre writes pm/handoffs/compact/auto-<UTC stamp>.md in a repo with a ledger; post names it
A="$R/pm/handoffs/compact"
# (the pre run above already wrote it: stdout holds no path, only the instructions)
lacks pre-auto "auto-" "$out"
n="$(ls "$A" 2>/dev/null | grep -c '^auto-[0-9]\{8\}T[0-9]\{6\}Z\.md$')"
[ "$n" -ge 1 ] || { echo "FAIL pre wrote no auto-<stamp>.md in $A"; fail=1; }
af="$(for x in "$A"/auto-*.md; do echo "$x"; done | tail -n 1)"
body="$(cat "$af" 2>/dev/null)"
has auto-file "## rk list" "$body"; has auto-file "T-1" "$body"
has auto-file "## rk recent -n 30" "$body"; has auto-file "## git status --short" "$body"
out="$(bash "$H" post)"; has post-auto "$af" "$out"; has post-auto "PreCompact hook" "$out"
# hunt finding 3: a session started in a subfolder of the repo (CLAUDE_PROJECT_DIR is the
# launch folder) gets the same blocks; pre writes into the repo's pm/, never a new one
mkdir -p "$R/paper/draft"
out="$(CLAUDE_PROJECT_DIR="$R/paper/draft" bash "$H" start)"
has sub-start "Ledger tool" "$out"; has sub-start "T-1" "$out"
out="$(CLAUDE_PROJECT_DIR="$R/paper/draft" bash "$H" post)"
has sub-post "Decisions and done work" "$out"; has sub-post "T-1" "$out"
out="$(CLAUDE_PROJECT_DIR="$R/paper/draft" bash "$H" pre)"; has sub-pre "Decisions and done work" "$out"
[ ! -e "$R/paper/draft/pm" ] || { echo "FAIL sub-pre: a pm/ was made in the subfolder"; fail=1; }
# newest by name wins, an older one is not named
A3="$(mktemp -d)"; mkdir -p "$A3/pm" "$A3/pm/handoffs/compact"; : > "$A3/pm/ledger.jsonl"
: > "$A3/pm/handoffs/compact/auto-20200101T000000Z.md"; : > "$A3/pm/handoffs/compact/auto-20300101T000000Z.md"
out="$(CLAUDE_PROJECT_DIR="$A3" bash "$H" post)"
has post-newest "auto-20300101T000000Z.md" "$out"; lacks post-newest "auto-2020" "$out"
# stale (older than an hour): not named, as the compact's pre did not write it
touch -t 202001010000 "$A3/pm/handoffs/compact/auto-20300101T000000Z.md" "$A3/pm/handoffs/compact/auto-20200101T000000Z.md"
out="$(CLAUDE_PROJECT_DIR="$A3" bash "$H" post)"; lacks post-stale "auto-" "$out"; lacks post-stale "State file written" "$out"
has post-stale "[surviving-compaction]" "$out"
touch "$A3/pm/handoffs/compact/auto-20300101T000000Z.md"
# hunt finding 11: the stamp is the UTC time only, not the file name's tail
out="$(CLAUDE_PROJECT_DIR="$A3" bash "$H" post)"; has post-fresh "(stamp 20300101T000000Z; ledger lists" "$out"
# the file is named next to the hand-kept handoff
printf '# h\n' > "$A3/pm/handoffs/compact/handoff-2026-01-01.md"
out="$(CLAUDE_PROJECT_DIR="$A3" bash "$H" post)"
has post-both "handoff-2026-01-01.md" "$out"; has post-both "auto-20300101T000000Z.md" "$out"
# Simulate BSD stat: a failed GNU probe may still write to stdout.
bsd="$(mktemp -d)"
cat > "$bsd/stat" <<'EOF'
#!/bin/sh
case "$1:$2" in
  -f:%m) echo 1700000000 ;;
  *) echo 'partial output from failed probe'; exit 1 ;;
esac
EOF
chmod +x "$bsd/stat"
out="$(CLAUDE_PROJECT_DIR="$A3" PATH="$(unixy "$bsd"):$PATH" bash "$H" post 2>&1)"
has bsd-both "handoff-2026-01-01.md" "$out"; has bsd-both "auto-20300101T000000Z.md" "$out"
lacks bsd-both "integer expression" "$out"
# git status goes into the file in a git repo
G="$(mktemp -d)"; mkdir -p "$G/pm"; : > "$G/pm/ledger.jsonl"; git init -q "$G" 2>/dev/null
CLAUDE_PROJECT_DIR="$G" bash "$H" pre >/dev/null
body="$(cat "$G"/pm/handoffs/compact/auto-*.md 2>/dev/null)"; has auto-git "?? pm/" "$body"
# no ledger: no file, no folder
E="$(mktemp -d)"; mkdir -p "$E/pm"
CLAUDE_PROJECT_DIR="$E" bash "$H" pre >/dev/null
[ -e "$E/pm/handoffs" ] && { echo "FAIL pre without ledger created pm/handoffs"; fail=1; }
out="$(CLAUDE_PROJECT_DIR="$E" bash "$H" post)"; lacks post-no-ledger "State file written" "$out"
# a write that fails: silent, exit 0, the usual instructions still printed
F="$(mktemp -d)"; mkdir -p "$F/pm"; : > "$F/pm/ledger.jsonl"; : > "$F/pm/handoffs"   # a file where the folder must go
out="$(CLAUDE_PROJECT_DIR="$F" bash "$H" pre 2>&1)"; rc=$?
[ "$rc" = 0 ] || { echo "FAIL pre with blocked folder exit $rc"; fail=1; }
has pre-blocked "Instructions for this summary" "$out"; lacks pre-blocked "mkdir" "$out"; lacks pre-blocked "File exists" "$out"
# rk missing: exit 0, no traceback; 0.3.2 (D-421 "Off without rk"): the compaction
# instructions need rk, so they are off; the launcher prints the install line instead
out="$(CLAUDE_PROJECT_DIR="$A3" missing "$H" pre 2>&1)"; rc=$?
[ "$rc" = 0 ] || { echo "FAIL pre without rk exit $rc"; fail=1; }; lacks pre-no-rk "Traceback" "$out"; lacks pre-no-rk "No such file" "$out"
lacks pre-no-rk "Instructions for this summary" "$out"; has pre-no-rk "rk is not installed" "$out"
# session in a git worktree: the open list and recent entries come from the main ledger
M="$(mktemp -d)"; W="$(mktemp -d)"
mkdir -p "$M/pm" "$M/.git/worktrees/wt" "$W/pm"
: > "$M/pm/ledger.jsonl"; : > "$W/pm/ledger.jsonl"
printf 'gitdir: %s/.git/worktrees/wt\n' "$M" > "$W/.git"
python3 -I "$RK" add task "fresh in main" --note n --desc d --repo "$M" >/dev/null
out="$(CLAUDE_PROJECT_DIR="$W" bash "$H" start)"; has wt-start "fresh in main" "$out"
out="$(CLAUDE_PROJECT_DIR="$W" bash "$H" post)"
has wt-post "fresh in main" "$out"; has wt-post "Decisions and done work" "$out"
# Local-only worktree: pm is absent here, the .git file names .git/worktrees/: the main ledger still counts.
W2="$(mktemp -d)"; cp "$W/.git" "$W2/.git"
out="$(CLAUDE_PROJECT_DIR="$W2" bash "$H" start)"; has wt-local "fresh in main" "$out"
# A submodule's .git file does not name .git/worktrees/: no ledger lines, even though rk could
# answer (A5, DB-80): the submodule sits inside $M, so rk finds $M's ledger through the parent
# folders; without the skip in _worktree_ledger this prints it, and the test fails.
mkdir -p "$M/sub"; printf 'gitdir: ../.git/modules/sub\n' > "$M/sub/.git"
grep -q "fresh in main" <<<"$(cd "$M/sub" && python3 -I "$RK" list)" ||
  { echo "FAIL submodule setup: rk cannot see the parent ledger (the test would prove nothing)"; fail=1; }
out="$(CLAUDE_PROJECT_DIR="$M/sub" bash "$H" start)"; lacks submodule-local "fresh in main" "$out"
out="$(CLAUDE_PROJECT_DIR="$M/sub" bash "$H" post)"; lacks submodule-local-post "fresh in main" "$out"
# stub rk: the real start_text.py composes the start block (I4) from a stub
# doctor --start
# (doctor.txt, exit code doctor.rc) and a stub list, so the cut at 3 lines is testable;
# ledger/ finds the repo; hook_texts.py is moved away: no session block. start_text.py comes
# by its import once rk.py is loaded, from a folder of the name it has in the package
PS="$(mktemp -d)/scripts"; cp -R "$(dirname "$RK")" "$PS"
mv "$PS/ledger/search/hook_texts.py" "$PS/hook_texts.off"
cat > "$PS/stub.py" <<'EOF'
import importlib.util
import sys
from pathlib import Path

sys.stdout.reconfigure(newline="\n")  # as rk does on Windows
here = Path(__file__).resolve().parent
a = sys.argv[1:]


def run(argv, merge):
    if argv[:2] == ["doctor", "--start"]:
        rc = here / "doctor.rc"
        return int(rc.read_text()) if rc.is_file() else 0, (here / "doctor.txt").read_text()
    if argv[:1] == ["list"]:
        return 0, "open 0 (stub list)\n"
    return 0, ""


if a == ["--version"]:  # the plugin's own version: no R7 line
    import json, os
    p = Path(os.environ["CLAUDE_PLUGIN_ROOT"]) / ".claude-plugin" / "plugin.json"
    print("rk " + json.loads(p.read_text())["version"])
if a[:1] == ["session-start"]:
    spec = importlib.util.spec_from_file_location("rk_stub_main", here / "rk.py")
    rk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rk)
    from research_kit.scripts.hook import start_text
    sys.exit(start_text.main(a, run))
EOF
printf '#!/bin/sh\nexec "%s" -I "%s" "$@"\n' "$(command -v python3)" "$PS/stub.py" > "$PS/rk$X"; runnable "$PS/rk$X"
printf '%s\n' "kit 0.9.0 (stub)" "AGENTS.md 2026-11-01a, kit 2026-11-13e: run /rk-sync" \
  "pm/kinds/paper.md 2026-11-01a, kit 2026-11-13b: run /rk-sync" "fourth line" > "$PS/doctor.txt"
out="$(RK_BIN="$PS/rk$X" bash "$H" start)"
has stub-doctor "kit 0.9.0 (stub)" "$out"; has stub-doctor "run /rk-sync" "$out"
has stub-doctor "pm/kinds/paper.md 2026-11-01a" "$out"
lacks stub-doctor "fourth line" "$out"; has stub-list "open 0 (stub list)" "$out"
[ "$(printf '%s\n' "$out" | wc -l | tr -d ' ')" -le 6 ] || { echo "FAIL stub block longer than function + explanation + 3 doctor + list"; fail=1; }
out="$(RK_BIN="$PS/rk$X" bash "$H" post)"; has stub-post "run /rk-sync" "$out"; has stub-post "[surviving-compaction]" "$out"
# doctor --start with 4 kit lines then 2 "spec: " lines: the cut keeps 3 kit lines, every spec: line passes
printf '%s\n' "kit 0.9.0 (stub)" "kit line two" "kit line three" "kit line four" \
  "spec: S-4 03-software-local-only-mode has no user decision labelled 03/SPEC (AGENTS.md 3.3)" \
  "spec: S-5 04-paper-x has no user decision labelled 04/SPEC (AGENTS.md 3.3)" > "$PS/doctor.txt"
out="$(RK_BIN="$PS/rk$X" bash "$H" start)"
has stub-spec "kit line three" "$out"; lacks stub-spec "kit line four" "$out"
has stub-spec "spec: S-4 03-software-local-only-mode" "$out"; has stub-spec "spec: S-5 04-paper-x" "$out"
[ "$(printf '%s\n' "$out" | grep -c '^spec: ')" = 2 ] || { echo "FAIL stub-spec: not exactly 2 spec: lines"; fail=1; }
# S-6 R4: 4 kit lines, then the claim lines: the cut keeps 3 kit lines, every claim line passes, before spec:
printf '%s\n' "kit 0.9.0 (stub)" "kit line two" "kit line three" "kit line four" \
  "stage: none claimed by this session" "S-4 claimed by bbbbbbbb; take over: rk stage-claim S-4" \
  "S-6 unclaimed by cccccccc: pause; take it: rk stage-claim S-6" \
  "spec: S-4 03-software-x has no user decision labelled 03/SPEC (AGENTS.md 3.3)" > "$PS/doctor.txt"
out="$(RK_BIN="$PS/rk$X" bash "$H" start)"
lacks stub-claim "kit line four" "$out"; has stub-claim "stage: none claimed by this session" "$out"
has stub-claim "S-4 claimed by bbbbbbbb; take over: rk stage-claim S-4" "$out"
[ "$(printf '%s\n' "$out" | grep -A3 '^kit line three$' | tr '\n' '|')" = "kit line three|stage: none claimed by this session|S-4 claimed by bbbbbbbb; take over: rk stage-claim S-4|S-6 unclaimed by cccccccc: pause; take it: rk stage-claim S-6|" ] ||
  { echo "FAIL stub-claim: claim lines not right after the kit lines"; fail=1; }
# real rk.py with a session id: the stage this session claims is named in the start block
C="$(mktemp -d)"; mkdir -p "$C/pm" && : > "$C/pm/ledger.jsonl"
python3 -I "$RK" add decision go --owner user --desc d --then nothing:d --because d --repo "$C" >/dev/null
CLAUDE_CODE_SESSION_ID=cccccccc-hook-test python3 -I "$RK" add stage paper-x --open --desc d --why d --why-by agent --from D-1 --repo "$C" >/dev/null
out="$(CLAUDE_PROJECT_DIR="$C" CLAUDE_CODE_SESSION_ID=cccccccc-hook-test bash "$H" start)"
has real-claim "stage: S-1 pm/stages/01-paper-x/ (claimed by this session)" "$out"
has real-claim "S-1   running cccccccc" "$out"
out="$(CLAUDE_PROJECT_DIR="$C" CLAUDE_CODE_SESSION_ID=dddddddd-hook-test bash "$H" start)"
has real-claim-other "stage: none claimed by this session" "$out"
has real-claim-other "S-1 claimed by cccccccc; take over: rk stage-claim S-1" "$out"
# D-214: another session unclaims S-1; the start block names the old holder and the reason
CLAUDE_CODE_SESSION_ID=dddddddd-hook-test python3 -I "$RK" stage-unclaim S-1 --note "pause for data" --repo "$C" >/dev/null
out="$(CLAUDE_PROJECT_DIR="$C" CLAUDE_CODE_SESSION_ID=dddddddd-hook-test bash "$H" start)"
has real-unclaim "S-1 unclaimed by cccccccc: pause for data; take it: rk stage-claim S-1" "$out"
lacks real-unclaim "S-1   running" "$out"
CLAUDE_CODE_SESSION_ID=cccccccc-hook-test python3 -I "$RK" stage-claim S-1 --repo "$C" >/dev/null
# the session id from the hook input (session_id) wins over the env; no id at all: no claim lines
out="$(printf '%s' '{"session_id": "cccccccc-hook-test", "hook_event_name": "SessionStart"}' |
  CLAUDE_PROJECT_DIR="$C" CLAUDE_CODE_SESSION_ID=dddddddd-hook-test bash "$H" start)"
has input-sid "stage: S-1 pm/stages/01-paper-x/ (claimed by this session)" "$out"
lacks input-sid "take over" "$out"
out="$(printf '%s' '{"hook_event_name": "SessionStart"}' | CLAUDE_PROJECT_DIR="$C" bash "$H" start)"
lacks no-sid "stage: " "$out"; lacks no-sid "take over" "$out"; has no-sid "S-1   running cccccccc" "$out"
# S-6 R7/R8: per-session files in pm/handoffs/compact/ only, token = claimed stage code, else sid8
K="$C/pm/handoffs/compact"; mkdir -p "$K" "$C/notes"
ina='{"session_id": "cccccccc-hook-test"}'; inb='{"session_id": "eeeeeeee-hook-test"}'
inn='{"session_id": "ffffffff-hook-test"}'
printf '# h\n' > "$K/handoff-2026-01-01.md"; touch -t 202601010000 "$K/handoff-2026-01-01.md"
printf '# h\n' > "$K/handoff-2026-01-02-01.md"; touch -t 202601020000 "$K/handoff-2026-01-02-01.md"
printf '# h\n' > "$K/handoff-2026-01-03-eeeeeeee.md"; touch -t 202601030000 "$K/handoff-2026-01-03-eeeeeeee.md"
printf '# h\n' > "$C/notes/handoff-2027-01-01.md"  # outside the folder: never found (DB-95)
out="$(printf '%s' "$ina" | CLAUDE_PROJECT_DIR="$C" bash "$H" pre)"
has tok-pre "Handoff file: $K/handoff-2026-01-02-01.md" "$out"
grep -q '^auto-[0-9]\{8\}T[0-9]\{6\}Z-01\.md$' <<<"$(ls "$K")" || { echo "FAIL tok-pre: no auto-<stamp>-01.md in $K"; fail=1; }
out="$(printf '%s' "$ina" | CLAUDE_PROJECT_DIR="$C" bash "$H" post)"
has tok-post "Handoff file: $K/handoff-2026-01-02-01.md" "$out"; has tok-post "-01.md. Read it next" "$out"
lacks tok-post "-01.md; ledger lists" "$out"; has tok-post "Z; ledger lists" "$out"  # hunt finding 11
out="$(printf '%s' "$inb" | CLAUDE_PROJECT_DIR="$C" bash "$H" post)"  # no claim: its sid8
has tok-sid8 "Handoff file: $K/handoff-2026-01-03-eeeeeeee.md" "$out"; lacks tok-sid8 "State file" "$out"
# none of its own: never another session's token-less file (hunt finding 1: a weeks-old
# handoff-2026-11-27.md of an older kit was named to every new session; DB-113 F4 for auto files)
out="$(printf '%s' "$inn" | CLAUDE_PROJECT_DIR="$C" bash "$H" post)"
lacks tok-legacy "handoff-2026-01-01.md" "$out"; lacks tok-legacy "notes/handoff" "$out"
has tok-legacy "no handoff file of this session (handoff-YYYY-MM-DD-<token>.md, token: ffffffff)" "$out"
out="$(printf '%s' '{"session_id": "jjjjjjjj-hook-test"}' | CLAUDE_PROJECT_DIR="$C" bash "$H" pre)"
lacks tok-legacy-pre "handoff-2026-01-01.md" "$out"; has tok-legacy-pre "No handoff file exists for this session" "$out"
out="$(CLAUDE_PROJECT_DIR="$C" bash "$H" pre)"  # no session id: the token-less file
has tok-none "Handoff file: $K/handoff-2026-01-01.md" "$out"
grep -q '^auto-[0-9]\{8\}T[0-9]\{6\}Z\.md$' <<<"$(ls "$K")" || { echo "FAIL tok-none: no token-less auto file"; fail=1; }
mv "$K/handoff-2026-01-01.md" "$C/notes/old-handoff.txt"
out="$(printf '%s' "$inn" | CLAUDE_PROJECT_DIR="$C" bash "$H" post)"
has tok-nofile "no handoff file of this session (handoff-YYYY-MM-DD-<token>.md, token: ffffffff)" "$out"
# start: a session without a claim sees the newest handoff of each open stage and its take-over
out="$(printf '%s' "$inb" | CLAUDE_PROJECT_DIR="$C" bash "$H" start)"
has start-stage "handoff S-1 01: $K/handoff-2026-01-02-01.md (modified " "$out"
has start-stage "; take over: rk stage-claim S-1" "$out"
out="$(printf '%s' "$ina" | CLAUDE_PROJECT_DIR="$C" bash "$H" start)"; lacks start-own "handoff S-1" "$out"
out="$(CLAUDE_PROJECT_DIR="$C" bash "$H" start)"; lacks start-nosid "handoff S-1" "$out"
# doctor fails (exit 2, text on stdout): nothing from it, the rest intact, exit 0
printf '%s\n' "usage: rk.py ...  (error: invalid choice: 'doctor')" > "$PS/doctor.txt"; echo 2 > "$PS/doctor.rc"
out="$(RK_BIN="$PS/rk$X" bash "$H" start)"; rc=$?
lacks doctor-fails "invalid choice" "$out"; has doctor-fails "open 0 (stub list)" "$out"; has doctor-fails "rk() " "$out"
[ "$rc" = 0 ] || { echo "FAIL doctor-fails exit $rc"; fail=1; }
# R8: the hook prints its own lines (up to the Ledger tool line), then what rk
# session-start prints for the budget the hook has left (I4); within 9,500 characters
for m in start post; do
  out="$(bash "$H" $m)"
  n="$(printf '%s\n' "$out" | grep -n '^# \[research-kit\] Ledger tool' | cut -d: -f1)"
  own="$(printf '%s\n' "$out" | head -n "${n:-0}")"
  want="$(cd "$R" && RK_HARNESS=claude-code "$RK_BIN" session-start --mode $m --budget $((9500 - ${#own} - 1)))"
  [ -n "$n" ] && [ "$(printf '%s\n' "$out" | tail -n +$((n + 1)))" = "$want" ] ||
    { echo "FAIL r8-$m: the hook's output past its own lines is not rk session-start's"; fail=1; }
  has "r8-$m" "T-1" "$want"; [ "${#out}" -lt 9500 ] || { echo "FAIL r8-$m: ${#out} characters"; fail=1; }
done
# DB-171: R8 compares two outputs of the same new code, so a change in both passes. The golden
# file holds the start and post text of 7d8bc65 (the hook before T-275 moved the start block
# into rk) for one fixed ledger, so such a drift shows. Normalized: the repo path, the rk()
# line (I3 changed it on purpose), the kit version and the age column. A wanted change of the
# text updates the golden file in the same commit.
GR="$(mktemp -d)"; mkdir -p "$GR/pm"
printf '%s\n' \
  '{"ts": "2026-01-05T09:00:00+00:00", "who": "lead", "ev": "add", "id": "T-1", "f": {"type": "task", "title": "first job", "status": "open", "owner": "sr1", "stage": "", "note": "n", "desc": "d", "links": [], "refs": []}}' \
  '{"ts": "2026-01-05T09:10:00+00:00", "who": "lead", "ev": "add", "id": "DB-1", "f": {"type": "debt", "title": "old wart", "status": "open", "owner": "lead", "stage": "", "note": "", "desc": "d", "links": [], "refs": []}}' \
  '{"ts": "2026-01-05T09:20:00+00:00", "who": "lead", "ev": "add", "id": "D-1", "f": {"type": "decision", "title": "keep the ledger plain", "status": "open", "owner": "user", "stage": "", "note": "", "desc": "d", "links": [], "refs": []}}' \
  '{"ts": "2026-01-05T09:30:00+00:00", "who": "lead", "ev": "add", "id": "T-2", "f": {"type": "task", "title": "second job", "status": "open", "owner": "lead", "stage": "", "note": "n", "desc": "d", "links": ["D-1"], "refs": []}}' \
  '{"ts": "2026-01-05T09:40:00+00:00", "who": "lead", "ev": "set", "id": "T-2", "f": {"status": "done", "note": "n\ndone", "reason": "done"}}' \
  > "$GR/pm/ledger.jsonl"
gold() { if [ -n "$X" ]; then tr '\\' /; else cat; fi | sed -E -e "s#$GR#<repo>#g" -e 's/^rk\(\) .*/rk() <the found rk>/' -e 's/^kit [^ ]+$/kit <version>/' \
  -e 's/^([A-Z]+-[0-9]+ +[a-z]+ +[^ ]+) +[0-9]+[a-z]+  /\1 <age>  /'; }
got="$(for m in start post; do echo "== $m"; CLAUDE_PROJECT_DIR="$GR" TZ=UTC bash "$H" $m | gold; done)"
[ "$got" = "$(cat "$TESTS/hooks/test-handoff-golden.txt")" ] ||
  { echo "FAIL golden: start/post text differs from test-handoff-golden.txt:"; diff <(printf '%s\n' "$got") "$TESTS/hooks/test-handoff-golden.txt"; fail=1; }
# R7: plugin.json and rk --version differ: one line names both and the two updates; equal: none
pv="$(jq -r .version "$CLAUDE_PLUGIN_ROOT/.claude-plugin/plugin.json")"
VB="$(mktemp -d)/rk$X"
printf '#!/bin/sh\n[ "$1" = --version ] && { echo "rk 9.9.9"; exit 0; }\nexec "%s" "$@"\n' "$RK_BIN" > "$VB"; runnable "$VB"
out="$(RK_BIN="$VB" bash "$H" start)"
has r7 "[research-kit] the plugin is $pv but rk is 9.9.9: ask the user to update both" "$out"; has r7 "uv tool upgrade research-kit" "$out"
[ "$(printf '%s\n' "$out" | grep -c 'the plugin is ')" = 1 ] || { echo "FAIL r7: not one version line"; fail=1; }
has r7 "T-1" "$out"
out="$(bash "$H" start)"; lacks r7-same "the plugin is " "$out"
# blind9 F4: an rk that fails --version, or prints no "rk <version>": one line naming its
# path and the install command
for v in 'echo "usage: rk [-h]" >&2; exit 2' 'echo "something else"; exit 0'; do
  OB="$(mktemp -d)/rk$X"
  printf '#!/bin/sh\n[ "$1" = --version ] && { %s; }\nexec "%s" "$@"\n' "$v" "$RK_BIN" > "$OB"; runnable "$OB"
  out="$(RK_BIN="$OB" bash "$H" start)"
  has f4 "[research-kit] rk at $OB is not research-kit's rk or too old: ask the user to run \"uv tool install git+https://github.com/xylophoneengine/research-kit\"" "$out"
  lacks f4 "the plugin is " "$out"
done
# crit1 m6: the rk() line quotes the path for the shell: a ' " $ or ` in it stays literal
# (no Windows file name holds a ")
q='"'; [ -z "$X" ] || { q=""; echo "left out: a \" in rk's path (no Windows file name holds one)"; }
QD="$(mktemp -d)/it's ${q}a${q} \$HOME \`x\`"; mkdir -p "$QD"; cp "$RK_BIN" "$QD/rk$X"
fl="$(RK_BIN="$QD/rk$X" bash "$H" start | grep -m1 '^rk() ')"
[ "$(bash -c "$fl; rk --version")" = "$("$RK_BIN" --version)" ] || { echo "FAIL m6: the rk() line does not run the path: $fl"; fail=1; }
# crit1 m1 / blind9 F1: a hung rk holds no session: each rk call is bounded
# (RK_HOOK_TIMEOUT), after the first one runs out no further rk call is made; exit 0,
# the slow child ended. DB-175: one line says the start block was cut short (start: the
# user sees it and the session gets it; post: the session gets it); pre: no such line
HB="$(mktemp -d)"; printf '#!/bin/sh\necho $$ >> "%s/pids"\nexec sleep 30\n' "$HB" > "$HB/rk$X"; runnable "$HB/rk$X"
HL="[research-kit] rk did not answer in $HT s: the start block is cut short. Check that \"$HB/rk$X\" --version answers in a terminal; if rk is only slow, set RK_HOOK_TIMEOUT (seconds, at most 12) in the environment Claude Code starts from."
for m in start post pre; do
  : > "$HB/pids"; t0=$SECONDS
  out="$(printf '{"session_id": "hhhhhhhh-hung"}' | HUNG= RK_BIN="$HB/rk$X" RK_HOOK_TIMEOUT=$HT bash "$H" $m)"; rc=$?
  [ "$rc" = 0 ] || { echo "FAIL hung-$m exit $rc"; fail=1; }
  [ $((SECONDS - t0)) -le $((10 + LATE)) ] || { echo "FAIL hung-$m took $((SECONDS - t0)) s"; fail=1; }
  [ "$(wc -l < "$HB/pids" | tr -d ' ')" = 1 ] || { echo "FAIL hung-$m: rk ran $(wc -l < "$HB/pids") times"; fail=1; }
  for p in $(cat "$HB/pids"); do kill -0 "$p" 2>/dev/null && { echo "FAIL hung-$m: rk still runs"; fail=1; kill "$p"; }; done
  lacks "hung-$m" "T-1" "$out"; lacks "hung-$m" "is not research-kit's rk" "$out"
  lacks "hung-$m" "not installed" "$out"
  case $m in
    start) [ "$(printf '%s' "$out" | jq -r .systemMessage 2>/dev/null)" = "$HL" ] || { echo "FAIL hung-start: no systemMessage: $out"; fail=1; }
      ctx="$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext 2>/dev/null)"
      has hung-start-context "rk() " "$ctx"; last hung-start-context "$HL" "$ctx";;
    post) last hung-post "$HL" "$out"; has hung-post "[surviving-compaction]" "$out"; lacks hung-post "systemMessage" "$out";;
    pre) lacks hung-pre "did not answer" "$out";;
  esac
done
# DB-199: at pre a hung rk leaves the auto state file's rk sections empty: each says why
HR="$(mktemp -d)"; mkdir -p "$HR/pm"; : > "$HR/pm/ledger.jsonl"
HUNG= CLAUDE_PROJECT_DIR="$HR" RK_BIN="$HB/rk$X" RK_HOOK_TIMEOUT=$HT bash "$H" pre </dev/null >/dev/null
body="$(cat "$HR"/pm/handoffs/compact/auto-*.md 2>/dev/null)"; HN="(rk did not answer in $HT s: nothing from rk here)"
has hung-auto "## rk list"$'\n'"$HN"$'\n'"## rk recent -n 30"$'\n'"$HN"$'\n'"## git status" "$body"
# DB-214: its git status section has the same bound: a hung git status leaves a line saying so,
# the hook ends in time and the git child is gone
HG="$(mktemp -d)"; GR="$(mktemp -d)"; mkdir -p "$GR/pm"; : > "$GR/pm/ledger.jsonl"
printf '#!/bin/sh\ncase "$*" in *status*) echo $$ >> "%s/pids"; exec sleep 30;; esac\nexec "%s" "$@"\n' "$HG" "$(command -v git)" > "$HG/git$X"; runnable "$HG/git$X"
t0=$SECONDS; HUNG= CLAUDE_PROJECT_DIR="$GR" PATH="$(unixy "$HG"):$PATH" RK_HOOK_TIMEOUT=$HT bash "$H" pre </dev/null >/dev/null
[ $((SECONDS - t0)) -le $((10 + LATE)) ] || { echo "FAIL hung-git took $((SECONDS - t0)) s"; fail=1; }
body="$(cat "$GR"/pm/handoffs/compact/auto-*.md 2>/dev/null)"
last hung-git "(git did not answer in $HT s: nothing from git here)" "$body"
[ -s "$HG/pids" ] || { echo "FAIL hung-git: git status never ran"; fail=1; }
for p in $(cat "$HG/pids" 2>/dev/null); do kill -0 "$p" 2>/dev/null && { echo "FAIL hung-git: git still runs"; fail=1; kill "$p"; }; done
# a normal start says nothing of it, also with an rk that needs a second
LB="$(mktemp -d)/rk$X"; printf '#!/bin/sh\nsleep 1\nexec "%s" "$@"\n' "$RK_BIN" > "$LB"; runnable "$LB"
out="$(RK_BIN="$LB" bash "$H" start)"; lacks hung-none "did not answer" "$out"; lacks hung-none "systemMessage" "$out"
# crit1 m3: an RK_BIN that is a file but cannot run counts as missing (the install line)
if [ -n "$X" ]; then
  echo "left out: an rk without the right to run (Windows has no such right)"
else
  NX="$(mktemp -d)/rk"; printf '{}\n' > "$NX"
  out="$(RK_BIN="$NX" HOME="$NOHOME" PATH="$NORKPATH" "$BASH" "$H" start)"
  case "$(printf '%s' "$out" | jq -r .systemMessage 2>/dev/null)" in "[research-kit] rk is not installed: "*) ;;
    *) echo "FAIL m3: not-executable RK_BIN is not missing: $out"; fail=1;; esac
fi
# crit1 B1 (R2): no hook file names a core module or core folder by path (release check step 4)
r2="$(grep -n -E '(^|[^[:alnum:]_])(rk|recall|ledger|rkindex|story|notes|ui|vectors|semantic|session|hook)\.py|skills/research-kit/(scripts|template|ui)' "$HOOKS"/*.sh "$HOOKS"/hooks.json | grep -v -E '/test-[^/]*\.sh:')"
[ -z "$r2" ] || { echo "FAIL r2: core path named: $r2"; fail=1; }
# R5 / R6 (D-297): rk missing. Start: the user sees the install line (systemMessage) and the
# session gets it as context; no function line, no start block; exit 0
I7='[research-kit] rk is not installed: ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address), then start a new session. Or, if the user would rather go without rk, they turn research-kit off: run "claude plugin disable research-kit@research-kit" (or turn it off in /plugin). Until then team briefs are refused and the start block and decision pointers are off.'
# 0.3.2 (D-421 "Off without rk"): the start notice also names what else is off until rk runs
# (D-537: edits and shell commands but a plain read)
OFF='Also off until then: every edit and every shell command but a plain read (ls, cat, grep, git log and the like), the compaction handoff lines and the kit notice.'
for d in "$R" "$(mktemp -d)"; do
  out="$(CLAUDE_PROJECT_DIR="$d" missing "$H" start)"; rc=$?
  [ "$rc" = 0 ] || { echo "FAIL r6-start exit $rc"; fail=1; }
  [ "$(printf '%s' "$out" | jq -r .systemMessage)" = "$I7 $OFF" ] || { echo "FAIL r6-start: no systemMessage: $out"; fail=1; }
  [ "$(printf '%s' "$out" | jq -r .hookSpecificOutput.hookEventName)" = SessionStart ] || { echo "FAIL r6-start: no SessionStart output"; fail=1; }
  has r6-start-context "$I7" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
  lacks r6-start "rk() " "$out"; lacks r6-start "T-1" "$out"
done
# after a compact: the compaction lines, then the install line as context; no start block
out="$(missing "$H" post)"; rc=$?
[ "$rc" = 0 ] || { echo "FAIL r6-post exit $rc"; fail=1; }
has r6-post "[surviving-compaction]" "$out"; last r6-post "$I7" "$out"; lacks r6-post "rk() " "$out"
lacks r6-post "Compare the summary" "$out"; lacks r6-post "systemMessage" "$out"
# each prompt: the install line as a systemMessage; 0.3.2 (D-421 "Off without rk"): the
# compact announcement needs rk, so without rk it is off (0.3.1 kept it as context)
g="$(missing "$SHIM/prompt-hook.sh" <<<'{"session_id": "s", "prompt": "which decisions bear on the ledger split?"}')"
[ "$(printf '%s' "$g" | jq -r .systemMessage)" = "$I7" ] || { echo "FAIL r6-prompt: $g"; fail=1; }
has r6-prompt-event '"hookEventName": "UserPromptSubmit"' "$g"   # D-555: the model is told too
has r6-prompt-context "$I7 Tell the user this, kindly, at the start of your reply" "$(printf '%s' "$g" | jq -r .hookSpecificOutput.additionalContext)"
g="$(missing "$SHIM/prompt-hook.sh" <<<'{"prompt":"ok, Get ready for the compact"}')"
[ "$(printf '%s' "$g" | jq -r .systemMessage)" = "$I7" ] || { echo "FAIL r6-prompt-compact: $g"; fail=1; }
lacks r6-prompt-compact "research-kit:surviving-compaction" "$g"
# PATH without jq (D-131: the hooks no longer use it): no notice, and both guards still decide
# (Windows: Git's own tools, which have no jq; a link to one would not find its library)
NJ=/usr/bin; [ -n "$X" ] || NJ="$(mktemp -d)"
[ -n "$X" ] || for t in python3 dirname find stat date head tail cat grep wc tr sed awk; do ln -s "$(command -v $t)" "$NJ/$t" 2>/dev/null; done
out="$(PATH="$NJ" /bin/bash "$H" start)"; rc=$?
lacks no-jq "jq not found" "$out"; has no-jq "T-1" "$out"
[ "$rc" = 0 ] || { echo "FAIL no-jq exit $rc"; fail=1; }
out="$(PATH="$NJ" /bin/bash "$H" post)"; lacks no-jq-post "jq not found" "$out"; has no-jq-post "T-1" "$out"
g="$(PATH="$NJ" /bin/bash "$SHIM/guard-delete.sh" <<<'{"tool_input":{"command":"git clean -fd"}}')"
has guard-delete-no-jq '"permissionDecision": "deny"' "$g"
g="$(PATH="$NJ" /bin/bash "$SHIM/ledger-guard.sh" <<<'{"tool_name":"Write","tool_input":{"file_path":"x/pm/ledger.jsonl"}}')"
has ledger-guard-no-jq '"permissionDecision": "deny"' "$g"
# the UserPromptSubmit hook (was an inline jq | grep in hooks.json)
g="$(PATH="$NJ" /bin/bash "$SHIM/prompt-hook.sh" <<<'{"prompt":"ok, Get ready for the compact"}')"
has prompt-no-jq "research-kit:surviving-compaction" "$g"
g="$(PATH="$NJ" /bin/bash "$SHIM/prompt-hook.sh" <<<'{"prompt":"compact the table"}')"
[ -z "$g" ] || { echo "FAIL prompt hook fired on: compact the table"; fail=1; }
# hunt finding 8: "compact" as an adjective is no announcement; common announcements fire
for p in "Prepare a compact table of the open debts, one row each." "prepare the compact summary for sr2" \
  "let's compact the table first" "claim stopping here is wrong" "Is the layout compact now?" \
  "make the table compact now" "the view looks compact now" "I'm stopping here to ask why it fails"; do
  g="$(bash "$SHIM/prompt-hook.sh" <<<"{\"prompt\":\"$p\"}")"
  [ -z "$g" ] || { echo "FAIL prompt hook fired on: $p"; fail=1; }
done
for p in "ok, time to compact now, write the handoff" "let's compact" "we are about to compact." \
  "compact now please" "prepare for compaction" "prepare for a compact" "Prepare the compact." \
  "I'm stopping here" "ready for compaction?" "going to compact the session" "please compact now" \
  "ok, compact now" "I will compact soon" "I'm stopping here for today" "I'm stopping here, thanks" \
  "commit and compact now" "let me compact now" "we are compacting now" "just compact now" \
  "gonna compact now" "I'm stopping here because I am tired" "I'm stopping here please write the handoff"; do
  g="$(bash "$SHIM/prompt-hook.sh" <<<"{\"prompt\":\"$p\"}")"
  has "prompt-fires: $p" "research-kit:surviving-compaction" "$g"
done
long="$(printf '%0300d' 0)"
g="$(PATH="$NJ" /bin/bash "$SHIM/prompt-hook.sh" <<<"{\"prompt\":\"get ready for compact $long\"}")"
[ -z "$g" ] || { echo "FAIL prompt hook fired on a prompt of 300+ characters"; fail=1; }
# no ledger: no function line
out="$(CLAUDE_PROJECT_DIR="$(mktemp -d)" PATH="$NJ" /bin/bash "$H" start)"; [ -z "$out" ] || { echo "FAIL no ledger, no jq printed: $out"; fail=1; }
out="$(CLAUDE_PROJECT_DIR="$(mktemp -d)" PATH="$NJ" /bin/bash "$H" post)"; lacks no-ledger-post "jq not found" "$out"; lacks no-ledger-post "rk() " "$out"
# 0.3.2 (D-421): the launcher replaces the 0.3.1 wrappers and their Python finder
# (find-python.sh): rk brings its own Python, so "no Python" is "no rk" (R5 rows above).
# An empty PATH (no cat, no python3, no rk on it): the launcher reads its input with
# builtins and the hooks run as before (exit 0: on Windows any other code than 0 or 2 can
# block the tool call); without any rk it refuses on its own
NP="$(unixy "$(mktemp -d)")"
out="$(PATH="$NP" /bin/bash "$H" start)"; rc=$?
has empty-path-start "T-1" "$out"; [ "$rc" = 0 ] || { echo "FAIL empty-path start exit $rc"; fail=1; }
g="$(PATH="$NP" /bin/bash "$SHIM/guard-delete.sh" <<<'{"tool_input":{"command":"rm f"}}')"
has empty-path-guard '"permissionDecision": "deny"' "$g"
g="$(PATH="$NP" /bin/bash "$SHIM/ledger-guard.sh" <<<'{"tool_name":"Edit","tool_input":{"file_path":"C:\\r\\pm\\ledger.jsonl"}}')"
has empty-path-ledger '"permissionDecision": "deny"' "$g"; has empty-path-ledger "$RK_BIN" "$g"
for m in start post pre; do
  out="$(unset RK_HOOK_BIN; RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NP" /bin/bash "$H" $m)"; rc=$?
  has "no-rk-empty-path-$m" "[research-kit] rk is not installed" "$out"; [ "$rc" = 0 ] || { echo "FAIL no-rk empty path $m exit $rc"; fail=1; }
done
g="$(unset RK_HOOK_BIN; RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NP" /bin/bash "$SHIM/ledger-guard.sh" <<<'{"tool_name":"Edit","tool_input":{"file_path":"C:\\r\\pm\\ledger.jsonl"}}')"
has no-rk-empty-path-ledger '"permissionDecision": "deny"' "$g"; has no-rk-empty-path-ledger "rk is not installed" "$g"
# Windows (simulated: OSTYPE=msys): the launcher takes rk.exe, never a plain rk beside it
# (lookup order, old and crashed rk: test-rk-hook.sh)
# (rk first: Git's bash takes "rk" for a "rk.exe" that is there)
FW="$(unixy "$(mktemp -d)")"; printf '#!/bin/sh\nexit 7\n' > "$FW/rk"; cp "$RK_BIN" "$FW/rk.exe"; chmod +x "$FW/rk.exe" "$FW/rk"
out="$(unset RK_HOOK_BIN; OSTYPE=msys RK_BIN= HOME="$NOHOME" PATH="$FW:$NORKPATH" /bin/bash "$H" start)"
has win-exe "[research-kit] Ledger tool" "$out"; lacks win-exe "failed on its hook entry" "$out"
out="$(unset RK_HOOK_BIN; OSTYPE=darwin23 RK_BIN= HOME="$NOHOME" PATH="$FW:$NORKPATH" /bin/bash "$H" start)"
has posix-rk "[research-kit] rk at $FW/rk failed on its hook entry (rk hook start, exit 7)" "$out"
# DB-113 F3: a session in a local-only linked worktree uses the main checkout's pm/handoffs/compact
WK="$M/pm/handoffs/compact"; mkdir -p "$WK"
printf '# h\n' > "$WK/handoff-2026-01-05-gggggggg.md"
ing='{"session_id": "gggggggg-hook-test"}'
out="$(printf '%s' "$ing" | CLAUDE_PROJECT_DIR="$W2" bash "$H" post)"
has wt-handoff "Handoff file: $WK/handoff-2026-01-05-gggggggg.md" "$out"
out="$(printf '%s' "$ing" | CLAUDE_PROJECT_DIR="$W2" bash "$H" pre)"
has wt-pre "Handoff file: $WK/handoff-2026-01-05-gggggggg.md" "$out"
grep -q '^auto-[0-9]\{8\}T[0-9]\{6\}Z-gggggggg\.md$' <<<"$(ls "$WK")" || { echo "FAIL wt-pre: no auto file in the main checkout $WK"; fail=1; }
[ ! -e "$W2/pm" ] || { echo "FAIL wt-pre: a pm/ was made in the worktree $W2"; fail=1; }
out="$(printf '%s' "$ing" | CLAUDE_PROJECT_DIR="$W2" bash "$H" post)"
has wt-auto "State file written by this compact" "$out"; has wt-auto "$WK/auto-" "$out"
# DB-113 F4: a session with an id never takes a token-less auto file (it is a session without an id's)
printf '# a\n' > "$K/auto-20300101T000000Z.md"; touch "$K/auto-20300101T000000Z.md"
out="$(printf '%s' "$inn" | CLAUDE_PROJECT_DIR="$C" bash "$H" post)"; lacks auto-other-session "State file written" "$out"
out="$(CLAUDE_PROJECT_DIR="$C" bash "$H" post)"; has auto-no-sid "State file written" "$out"
# DB-292: an automatic compact is named as one (the trigger PreCompact got, kept in the state
# file); a teammate's state file is not the lead's; the file's age is said as it is
AT="$(mktemp -d)"; mkdir -p "$AT/pm"; : > "$AT/pm/ledger.jsonl"; AK="$AT/pm/handoffs/compact"
cj() { printf '{"session_id": "kkkkkkkk-hook-test"%s}' "${2:-}" | CLAUDE_PROJECT_DIR="$AT" bash "$H" "$1"; }
state() { for x in "$AK"/auto-*.md; do echo "$x"; done | tail -n 1; }
AUTO="This compact was automatic"
out="$(cj pre ', "trigger": "auto"')"; has trig-pre "Instructions for this summary" "$out"
has trig-file "trigger: auto" "$(cat "$(state)")"
out="$(cj post)"; has trig-auto "$AUTO" "$out"; has trig-auto "no /compact is needed now" "$out"
has trig-age "as of that time, not of the compact" "$out"; has trig-age "may miss what came after" "$out"
lacks trig-age "status as of the compact" "$out"
out="$(cj post ', "agent_id": "ajr1-1"')"; lacks trig-agent-post "$AUTO" "$out"
sleep 1; cj pre ', "trigger": "manual"' >/dev/null; mf="$(state)"
out="$(cj post)"; lacks trig-manual "$AUTO" "$out"; has trig-manual "$mf" "$out"
sleep 1; cj pre ', "trigger": "auto", "agent_id": "ajr1-1"' >/dev/null
out="$(cj post)"; lacks trig-agent "$AUTO" "$out"; has trig-agent "$mf" "$out"
out="$(cj post ', "agent_id": "ajr1-1"')"; has trig-own "$(state)" "$out"; lacks trig-own "$AUTO" "$out"
# a pane teammate is a session of its own, without agent_id: its process tells (as in
# test-ledger-guard.sh); a lead started with --agent still names the compact
fake() { # fake <args>: pid of a process whose command line holds the args
  python3 -c 'import time; time.sleep(600)' fake-claude "$@" </dev/null >/dev/null 2>&1 &
  local p=$! i=0
  while [ $i -lt 600 ] && ! grep -q -e "$1" <<<"$(ps -o args= -p "$p")"; do sleep 0.1; i=$((i + 1)); done
  echo "$p"
}
pj() { # pj <CLAUDE_PID> <mode> <more input>
  printf '{"session_id": "pppppppp-hook-test", "agent_type": "general-purpose"%s}' "${3:-}" |
    CLAUDE_PID="$1" CLAUDE_CODE_SESSION_ID=pppppppp-hook-test CLAUDE_PROJECT_DIR="$AT" bash "$H" "$2"; }
if [ -n "$X" ]; then
  echo "left out: pane teammates (Windows has no ps that shows a command line)"
else
TP="$(fake --agent-id m@t --agent-name m --team-name t)"; LP="$(fake --agent general-purpose)"
sleep 1; pj "$TP" pre ', "trigger": "auto"' >/dev/null; mf="$(state)"
out="$(pj "$TP" post)"; lacks trig-pane "$AUTO" "$out"; has trig-pane "State file written" "$out"; has trig-pane "$mf" "$out"
out="$(pj "$LP" post)"; has trig-pane-lead "$AUTO" "$out"
kill "$TP" "$LP" 2>/dev/null
fi
sleep 1; cj pre ', "trigger": "auto\n## x"' >/dev/null; lacks trig-odd "trigger:" "$(cat "$(state)")"
out="$(cj post)"; lacks trig-unknown "$AUTO" "$out"; has trig-unknown "$(state)" "$out"
# T-696 (D-728): Claude Code's background compact keeps the messages written while its summary
# was made: the hook prints the start block only. It is told by the session log: the agent
# answered after the PreCompact hook ran. The log's own word for the kind (precomputed) is
# written after this hook, so a log without a later answer counts as the old kind.
NW="$(mktemp -d)"; mkdir -p "$NW/pm/handoffs/compact"; : > "$NW/pm/ledger.jsonl"
python3 -I "$RK" add task "open job" --note n --desc d --repo "$NW" >/dev/null
NH="$NW/pm/handoffs/compact/handoff-2026-01-01-llllllll.md"; printf '# h\n' > "$NH"
NL="$(native "$(mktemp -d)")/log.jsonl"; JUST="Context was just compacted"; OWN="Read your own order"
nj() { # nj <mode> <more input>
  printf '{"session_id": "llllllll-hook-test", "transcript_path": "%s"%s}' "$NL" "${2:-}" |
    CLAUDE_PROJECT_DIR="$NW" bash "$H" "$1"; }
said() { printf '{"type": "%s", "timestamp": "%s-01-01T00:00:00.000Z"%s}\n' "$1" "$2" "${3:-}"; }
old() { has "$1" "$JUST" "$2"; has "$1" "Resume steps" "$2"; has "$1" "$NH" "$2"; has "$1" "State file written" "$2"; }
nj pre ', "trigger": "auto"' >/dev/null
{ said assistant 2020; said user 2099; said assistant 2099; } > "$NL"
out="$(nj post)"; lacks new-kind "[surviving-compaction]" "$out"; lacks new-kind "handoff-2026" "$out"
lacks new-kind "auto-" "$out"; has new-kind "Ledger tool" "$out"; has new-kind "T-1" "$out"
# the old kind: nothing of the agent after the hook, whatever else came in meanwhile
{ said assistant 2020; said user 2099; said assistant 2099 ', "isSidechain": true'; } > "$NL"
out="$(nj post)"; old old-kind "$out"; has old-kind "$AUTO" "$out"
# the kind cannot be told: a broken line, an empty log, none
{ said assistant 2020; printf '{"type": "assistant", "timest\n[1]\n'; } > "$NL"; old kind-broken "$(nj post)"
: > "$NL"; old kind-empty "$(nj post)"
rm -f -- "$NL"; old kind-no-log "$(nj post)"
# a subagent reads its own order again, never the lead's handoff file (DB-347); the log in its
# input is the lead's
said assistant 2099 > "$NL"
out="$(nj pre ', "trigger": "auto", "agent_id": "ajr1-1"')"
has helper-pre "$OWN" "$out"; lacks helper-pre "andoff file" "$out"; has helper-pre "End with the single next step." "$out"
out="$(nj post ', "agent_id": "ajr1-1"')"
has helper-post "$JUST" "$out"; has helper-post "$OWN" "$out"; has helper-post "State file written" "$out"
lacks helper-post "$NH" "$out"; lacks helper-post "Resume steps" "$out"; lacks helper-post "next to the handoff" "$out"
if [ -z "$X" ]; then  # a teammate in a pane too (Windows: left out, as above)
TP="$(fake --agent-id m@t --agent-name m --team-name t)"
out="$(printf '{"session_id": "llllllll-hook-test"}' | CLAUDE_PID="$TP" CLAUDE_CODE_SESSION_ID=llllllll-hook-test CLAUDE_PROJECT_DIR="$NW" bash "$H" post)"
has helper-pane "$OWN" "$out"; lacks helper-pane "$NH" "$out"; kill "$TP" 2>/dev/null
fi
# a typed /compact is the old kind, whatever the log holds
sleep 1; nj pre ', "trigger": "manual"' >/dev/null
out="$(nj post)"; old kind-typed "$out"; lacks kind-typed "$AUTO" "$out"

# T-549 (D-666), ended by D-728: rk says no more that an automatic compact has started, and
# PreCompact leaves no mark. A mark of an older rk is still said once and taken away.
BG="An automatic compact has started in the background"
MR="$(mktemp -d)"; mkdir -p "$MR/pm/handoffs/compact" "$MR/src"; : > "$MR/pm/ledger.jsonl"; : > "$MR/src/a.py"
python3 -I "$RK" add decision "guard the pointer file" --owner user --desc d --then nothing:test --because b --ref src/a.py --repo "$MR" >/dev/null
MC="$(mktemp -d)"
mh() { XDG_CACHE_HOME="$MC" CLAUDE_PROJECT_DIR="$MR" bash "$@"; }  # one cache, one repo
mk_() { printf '%s' "$MC/research-kit/sessions/compact-${1:-mmmmmmmm-mark}.json"; }
mpre() { printf '{"session_id": "%s", "trigger": "%s"%s}' "${3:-mmmmmmmm-mark}" "$1" "${2:-}" | mh "$H" pre >/dev/null; }
mprompt() { printf '{"session_id": "%s", "prompt": "please go on with the work"%s}' "${1:-mmmmmmmm-mark}" "${2:-}" | mh "$SHIM/prompt-hook.sh"; }
mbash() { printf '{"session_id": "%s", "tool_name": "Bash", "tool_input": {"command": "%s"}%s}' "${2:-mmmmmmmm-mark}" "$1" "${3:-}" | mh "$SHIM/guard-delete.sh"; }
medit() { printf '{"session_id": "%s", "tool_name": "Edit", "tool_input": {"file_path": "%s"}}' "$1" "$2" | mh "$SHIM/ledger-guard.sh"; }
ctx() { printf '%s' "$1" | jq -r .hookSpecificOutput.additionalContext 2>/dev/null; }
marked() { [ -f "$(mk_ "${2:-}")" ] || { echo "FAIL $1: no mark"; fail=1; }; }
unmarked() { [ ! -e "$(mk_ "${2:-}")" ] || { echo "FAIL $1: a mark is there"; fail=1; }; }

mold() { printf '{"line": "[surviving-compaction] %s"}' "$BG" > "$(mk_)"; }  # an older rk's mark

mkdir -p "$MC/research-kit/sessions"
mpre auto; unmarked mark-auto; g="$(mprompt)"; lacks mark-auto "$BG" "$g"; g="$(mbash ls)"; lacks mark-auto "$BG" "$g"
MH="$MR/pm/handoffs/compact/handoff-2026-01-01-mmmmmmmm.md"; printf '# h\n' > "$MH"
mpre auto; unmarked mark-file; g="$(mprompt)"; lacks mark-file "$MH" "$g"; g="$(mbash ls)"; lacks mark-file "$MH" "$g"
mold; g="$(mprompt)"; has mark-prompt "$BG" "$g"; unmarked mark-prompt
g="$(mprompt)"; lacks mark-once "$BG" "$g"
mold; g="$(mbash ls)"; has mark-bash "$BG" "$(ctx "$g")"
printf '%s' "$g" | jq -e '.hookSpecificOutput | .hookEventName == "PreToolUse" and (has("permissionDecision") | not)' >/dev/null 2>&1 || { echo "FAIL mark-bash: $g"; fail=1; }
g="$(mbash ls)"; lacks mark-bash-once "$BG" "$g"
mold; mpre auto; unmarked mark-pre; mold; mpre manual; unmarked mark-manual
# a refusal and a question come out as without a mark; the mark stays for the next call
for c in 'rm -rf src' 'git reset --hard'; do
  want="$(mbash "$c")"; has "mark-guard $c" permissionDecision "$want"
  mold; got="$(mbash "$c")"
  [ "$got" = "$want" ] || { echo "FAIL mark-guard $c changed: $got"; fail=1; }
  marked "mark-guard $c"
  has "mark-guard-after $c" "$BG" "$(ctx "$(mbash ls)")"
done
# Edit: the line alone, and in one JSON with recall's pointers
mold; g="$(medit mmmmmmmm-mark "$MR/other.txt")"; has mark-edit "$BG" "$(ctx "$g")"; unmarked mark-edit
mold; g="$(medit mmmmmmmm-mark "$MR/src/a.py")"
[ "$(printf '%s' "$g" | jq -s length)" = 1 ] || { echo "FAIL mark-edit-ptr not one JSON: $g"; fail=1; }
has mark-edit-ptr "$BG" "$(ctx "$g")"; has mark-edit-ptr "D-1" "$(ctx "$g")"
# post-compact and a session start take it away unsaid
mold; printf '{"session_id": "mmmmmmmm-mark"}' | mh "$H" post >/dev/null; unmarked mark-post
mold; printf '{"session_id": "mmmmmmmm-mark", "source": "resume"}' | mh "$H" start >/dev/null; unmarked mark-start
# older than an hour: removed unsaid
mold; touch -t 202001010000 "$(mk_)"; g="$(mbash ls)"; lacks mark-old "$BG" "$g"; unmarked mark-old
# another session's mark, and a subagent's call under this session's id
mold; g="$(mbash ls nnnnnnnn-other)"; lacks mark-other "$BG" "$g"; marked mark-other
g="$(mbash ls mmmmmmmm-mark ', "agent_id": "ajr1-1"')"; lacks mark-sub "$BG" "$g"; marked mark-sub
g="$(mprompt mmmmmmmm-mark)"; has mark-own "$BG" "$g"
# a teammate's compact leaves none and keeps the lead's
mpre auto ', "agent_id": "ajr1-1"'; unmarked mark-teammate
if [ -z "$X" ]; then  # (Windows: left out, as above)
TP="$(fake --agent-id m@t --agent-name m --team-name t)"
printf '{"session_id": "mmmmmmmm-mark", "trigger": "auto"}' | CLAUDE_PID="$TP" CLAUDE_CODE_SESSION_ID=mmmmmmmm-mark mh "$H" pre >/dev/null
unmarked mark-pane; kill "$TP" 2>/dev/null
fi
# Codex, opencode, Vibe: no mark
for h in codex opencode vibe; do
  printf '{"session_id": "mmmmmmmm-mark", "trigger": "auto", "cwd": "%s"}' "$MR" | RK_HARNESS=$h mh "$H" pre >/dev/null
  unmarked "mark-$h"
done
# no usable cache (no HOME): the summary's lines as before, no error
g="$(unset XDG_CACHE_HOME; printf '{"session_id": "mmmmmmmm-mark", "trigger": "auto"}' | HOME=/dev/null USERPROFILE="$RK" CLAUDE_PROJECT_DIR="$MR" bash "$H" pre 2>&1)"
has mark-nohome "Instructions for this summary" "$g"; lacks mark-nohome "Traceback" "$g"
# a mark that cannot be read changes nothing
printf 'not json' > "$(mk_)"; g="$(mbash ls 2>&1)"; [ -z "$g" ] || { echo "FAIL mark-broken: $g"; fail=1; }
# six calls at once: the line comes once, and nothing is left behind
mold; g="$(for i in 1 2 3 4 5 6; do mbash ls & done; wait)"
n="$(printf '%s' "$g" | grep -o "$BG" | wc -l | tr -d ' ')"; [ "$n" = 1 ] || { echo "FAIL mark-parallel: said $n times"; fail=1; }
g="$(ls -A "$MC/research-kit/sessions" | grep compact-)"; [ -z "$g" ] || { echo "FAIL mark-parallel: left $g"; fail=1; }
# a project without pm/: no mark either, with a handoff file or without
MP="$(mktemp -d)"; MR1="$MR"; MR="$MP"; mpre auto; unmarked mark-nopm
printf '# h\n' > "$MP/handoff-2026-01-01-mmmmmmmm.md"; mpre auto; unmarked mark-nopm-file
g="$(mprompt)"; MR="$MR1"; lacks mark-nopm-file "$MP/handoff-2026" "$g"
# DB-113 F6: a stage without an NN code has the token S-<n>: handoff and auto file carry it
Q="$(mktemp -d)"; mkdir -p "$Q/pm/handoffs/compact" && : > "$Q/pm/ledger.jsonl"
python3 -I "$RK" add stage old-x --imported --source a:1 --status open --owner lead --repo "$Q" >/dev/null
CLAUDE_CODE_SESSION_ID=hhhhhhhh-hook-test python3 -I "$RK" stage-claim S-1 --repo "$Q" >/dev/null
printf '# h\n' > "$Q/pm/handoffs/compact/handoff-2026-01-04-S-1.md"
inh='{"session_id": "hhhhhhhh-hook-test"}'
out="$(printf '%s' "$inh" | CLAUDE_PROJECT_DIR="$Q" bash "$H" pre)"
has tok-sn "Handoff file: $Q/pm/handoffs/compact/handoff-2026-01-04-S-1.md" "$out"
grep -q '^auto-[0-9]\{8\}T[0-9]\{6\}Z-S-1\.md$' <<<"$(ls "$Q/pm/handoffs/compact")" || { echo "FAIL tok-sn: no auto-<stamp>-S-1.md"; fail=1; }
# DB-113 F6: rk token fails (an older rk): the token falls back to the sid8
P2="$(mktemp -d)/rk$X"
cat > "${P2%/*}/stub.py" <<'EOF'
import sys
a = sys.argv[1:]
if a[:1] == ["token"]:
    print("usage: rk.py ... (error: invalid choice: 'token')"); sys.exit(2)
if a[:1] == ["list"]:
    print("open 0 (stub list)")
EOF
printf '#!/bin/sh\nexec "%s" -I "%s" "$@"\n' "$(command -v python3)" "${P2%/*}/stub.py" > "$P2"; runnable "$P2"
printf '# h\n' > "$Q/pm/handoffs/compact/handoff-2026-01-06-iiiiiiii.md"
ini='{"session_id": "iiiiiiii-hook-test"}'
out="$(printf '%s' "$ini" | RK_BIN="$P2" CLAUDE_PROJECT_DIR="$Q" bash "$H" post)"
has tok-rk-fails "Handoff file: $Q/pm/handoffs/compact/handoff-2026-01-06-iiiiiiii.md" "$out"
# DB-157: rows the session block's running part names leave the open list and the recent
# events; (a) the list's header counts what is left, (b) the recent list still shows 15 rows,
# taken from older events
DQ="$(mktemp -d)"; mkdir -p "$DQ/pm" && : > "$DQ/pm/ledger.jsonl"
python3 -I "$RK" add debt "old wart" --desc d --repo "$DQ" >/dev/null
for i in $(seq 1 18); do python3 -I "$RK" add task "job $i" --note n --desc d --repo "$DQ" >/dev/null; done
for i in 1 2; do CLAUDE_CODE_SESSION_ID=kkkkkkkk-hook-test python3 -I "$RK" start T-$i --repo "$DQ" >/dev/null 2>&1; done
ink='{"session_id": "kkkkkkkk-hook-test"}'
out="$(CLAUDE_PROJECT_DIR="$DQ" bash "$H" start)"  # no session id: nothing removed, rk's own header
has db157-nosid "open 19 (running 2): task 18, debt 1" "$out"
for m in start post; do
  out="$(printf '%s' "$ink" | CLAUDE_PROJECT_DIR="$DQ" bash "$H" $m)"
  has "db157-$m-focus" "- T-1 " "$out"  # the running part names T-1 and T-2 (the premise)
  has "db157-$m" "open 17 (running 0): task 16, debt 1" "$out"
  lacks "db157-$m" "open 19 (running 2)" "$out"
  [ "$(printf '%s\n' "$out" | grep -c '^T-[0-9]* ')" = 16 ] ||
    { echo "FAIL db157-$m: open list rows are not 16 (18 tasks, 2 named above)"; fail=1; }
done
rows="$(printf '%s\n' "$out" | grep -c '^[0-9]\{4\}-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9] ')"
[ "$rows" = 15 ] || { echo "FAIL db157-post: $rows recent rows, want 15"; fail=1; }
lacks db157-post " T-1 running: " "$out"; has db157-post " add T-4 open: job 4" "$out"
lacks db157-post " add T-3 open: job 3" "$out"  # the 16th: beyond the window
out="$(CLAUDE_PROJECT_DIR="$DQ" bash "$H" post)"  # no session id: rk recent -n 15 as is
rows="$(printf '%s\n' "$out" | grep -c '^[0-9]\{4\}-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9] ')"
[ "$rows" = 15 ] || { echo "FAIL db157-post-nosid: $rows recent rows, want 15"; fail=1; }
has db157-post-nosid " T-1 running: " "$out"; lacks db157-post-nosid " add T-4 open" "$out"
# 0.3.2 (B1): rk refuses an unknown event (exit 2); the launcher never blocks: exit 0, a notice
"$RK_HOOK_BIN" hook bogus </dev/null >/dev/null 2>&1; [ $? = 2 ] || { echo "FAIL rk hook: unknown event does not exit 2"; fail=1; }
g="$(bash "$H" bogus 2>/dev/null)"; [ $? = 0 ] || { echo "FAIL launcher: unknown event does not exit 0"; fail=1; }
has unknown-event '"systemMessage": "[research-kit] rk at ' "$g"

# R18 (T-262): the prompt hook tells a session once that plugin.json on disk names
# another version than the session started with; quiet when it cannot read it
KP="$(mktemp -d)"; mkdir -p "$KP/.claude-plugin"; KC="$(mktemp -d)"
kv() { printf '{"name": "research-kit", "version": "%s"}\n' "$1" > "$KP/.claude-plugin/plugin.json"; }
kp() { (export CLAUDE_PLUGIN_ROOT="$KP" XDG_CACHE_HOME="$KC" CLAUDE_PROJECT_DIR="$R"
  bash "$SHIM/prompt-hook.sh" <<<"{\"session_id\": \"$1\", \"prompt\": \"ok\"}"); }
ks() { (export CLAUDE_PLUGIN_ROOT="$KP" XDG_CACHE_HOME="$KC" CLAUDE_PROJECT_DIR="$R"
  bash "$H" start <<<"{\"session_id\": \"$1\", \"source\": \"startup\"}" >/dev/null); }
kv 0.3.0; ks kit-a
g="$(kp kit-a)"; lacks kit-none "[research-kit] The kit on disk" "$g"
kv 0.3.1; g="$(kp kit-a)"
has kit-once "The kit on disk is now 0.3.1; this session started with 0.3.0" "$g"
has kit-once "compact or restart" "$g"
g="$(kp kit-a)"; lacks kit-twice "The kit on disk" "$g"
# DB-194: told is per version: a later kit is named once more
kv 0.3.2; g="$(kp kit-a)"; has kit-twice-newer "now 0.3.2; this session started with 0.3.0" "$g"
g="$(kp kit-a)"; lacks kit-twice-newer-again "The kit on disk" "$g"
ks kit-a; g="$(kp kit-a)"; lacks kit-restart "The kit on disk" "$g"  # new start: 0.3.2
g="$(kp kit-new)"; lacks kit-nostart "The kit on disk" "$g"  # first seen now: recorded
kv 0.3.3; g="$(kp kit-new)"; has kit-nostart-once "now 0.3.3; this session started with 0.3.2" "$g"
kpm() { (export CLAUDE_PLUGIN_ROOT="$KP" XDG_CACHE_HOME="$KC"
  missing "$SHIM/prompt-hook.sh" <<<"{\"session_id\": \"$1\", \"prompt\": \"ok\"}"); }
ks kit-m; kv 0.3.4; g="$(kpm kit-m)"  # missing rk: the install line only
# 0.3.2 (D-421 "Off without rk"): the kit notice needs rk, so it is off while rk is missing
has kit-nork '"systemMessage"' "$g"; lacks kit-nork "now 0.3.4; this session started with 0.3.3" "$g"
# unreadable plugin.json: no notice, no traceback, exit 0, and no notice later either
ks kit-u; printf 'not json' > "$KP/.claude-plugin/plugin.json"
g="$(kp kit-u 2>&1)"; rc=$?; [ "$rc" = 0 ] || { echo "FAIL kit-bad rc $rc"; fail=1; }
lacks kit-bad "The kit on disk" "$g"; lacks kit-bad "Traceback" "$g"
if [ -n "$X" ]; then
  echo "left out: a plugin.json without the right to read (chmod takes none away on Windows)"
else
kv 0.3.9; chmod 000 "$KP/.claude-plugin/plugin.json"; g="$(kp kit-u 2>&1)"
lacks kit-noread "The kit on disk" "$g"; lacks kit-noread "Traceback" "$g"
chmod 644 "$KP/.claude-plugin/plugin.json"
fi
kv 0.3.4
g="$(kp kit-u)"; lacks kit-back "The kit on disk" "$g"
# state that cannot be written (cache is a file): quiet, no traceback, never a notice per prompt
KF="$(mktemp)"; kv 0.3.4; KCK="$KC"; KC="$KF"
ks kit-w 2>/dev/null; kv 0.3.5; g="$(kp kit-w 2>&1)"; KC="$KCK"
lacks kit-ro "The kit on disk" "$g"; lacks kit-ro "Traceback" "$g"
g="$(kp '../evil')"; lacks kit-badsid "The kit on disk" "$g"; lacks kit-badsid "Traceback" "$g"
[ -e "$KC/research-kit/evil.json" ] && { echo "FAIL kit-badsid wrote outside sessions/"; fail=1; }
# crit1 f1: a relative XDG_CACHE_HOME is ignored (XDG spec): ~/.cache, never the cwd (the repo)
KH="$(mktemp -d)"; KW="$(mktemp -d)"
(cd "$KW" && export HOME="$KH" USERPROFILE="$KH" XDG_CACHE_HOME=relcache CLAUDE_PLUGIN_ROOT="$KP" CLAUDE_PROJECT_DIR="$R" &&
  bash "$H" start <<<'{"session_id": "kit-rel"}' >/dev/null)
[ -e "$KW/relcache" ] && { echo "FAIL kit-relxdg wrote under the cwd"; fail=1; }
[ -f "$KH/.cache/research-kit/sessions/kit-rel.json" ] || { echo "FAIL kit-relxdg no state in ~/.cache"; fail=1; }

# D-314: a session with no record is told once when plugin.json changed after its transcript
# was created; a kit older than the session is recorded silently (no transcript time: silent)
KT="$(mktemp)"
kpt() { (export CLAUDE_PLUGIN_ROOT="$KP" XDG_CACHE_HOME="$KC" CLAUDE_PROJECT_DIR="$R"
  bash "$SHIM/prompt-hook.sh" <<<"{\"session_id\": \"$1\", \"transcript_path\": \"$KT\", \"prompt\": \"ok\"}"); }
kv 0.4.0; touch -t 203001010000 "$KP/.claude-plugin/plugin.json"
if python3 -c 'import os, sys; sys.exit(not hasattr(os.stat("/"), "st_birthtime"))'; then
  g="$(kpt kit-seed)"; has kit-seed "The kit on disk (0.4.0) changed after this session started" "$g"
  has kit-seed "compact or restart" "$g"
  g="$(kpt kit-seed)"; lacks kit-seed-twice "The kit on disk" "$g"
fi  # Linux has no creation time: the seed stays silent there (kit-seed-quiet covers it)
touch -t 200001010000 "$KP/.claude-plugin/plugin.json"
g="$(kpt kit-seedq)"; lacks kit-seed-quiet "The kit on disk" "$g"
kv 0.4.1; g="$(kpt kit-seedq)"; has kit-seed-quiet-then "now 0.4.1; this session started with 0.4.0" "$g"

# D-313: a versioned install (cache/<mkt>/<plugin>/<version>/) keeps its old plugin.json after
# an update; the version installed now comes from installed_plugins.json ($CLAUDE_CONFIG_DIR)
KM="$(mktemp -d)/research-kit"; KD="$(mktemp -d)"
mkdir -p "$KM/0.5.0/.claude-plugin" "$KM/0.5.1/.claude-plugin" "$KD/plugins"
printf '{"version": "0.5.0"}\n' > "$KM/0.5.0/.claude-plugin/plugin.json"
printf '{"version": "0.5.1"}\n' > "$KM/0.5.1/.claude-plugin/plugin.json"
ki() { printf '{"version": 2, "plugins": {"research-kit-lit@m": [{"installPath": "%s/9.9.9", "version": "9.9.9"}], "research-kit@m": [{"scope": "user", "installPath": "%s/%s", "version": "%s"}]}}\n' "$KM" "$KM" "$1" "$1" > "$KD/plugins/installed_plugins.json"; }
# KPD: the session's project folder (default $R); ksi's $2: the SessionStart source
kpi() { (export CLAUDE_PLUGIN_ROOT="$KM/0.5.0" XDG_CACHE_HOME="$KC" CLAUDE_PROJECT_DIR="${KPD:-$R}" CLAUDE_CONFIG_DIR="$KD"
  bash "$SHIM/prompt-hook.sh" <<<"{\"session_id\": \"$1\", \"prompt\": \"ok\"}"); }
ksi() { (export CLAUDE_PLUGIN_ROOT="$KM/0.5.0" XDG_CACHE_HOME="$KC" CLAUDE_PROJECT_DIR="${KPD:-$R}" CLAUDE_CONFIG_DIR="$KD"
  bash "$H" start <<<"{\"session_id\": \"$1\", \"source\": \"${2:-startup}\"}" >/dev/null); }
ki 0.5.0; ksi inst-a; g="$(kpi inst-a)"; lacks inst-none "The kit on disk" "$g"
ki 0.5.1; g="$(kpi inst-a)"; has inst-once "now 0.5.1; this session started with 0.5.0" "$g"
g="$(kpi inst-a)"; lacks inst-twice "The kit on disk" "$g"
# DB-194: told is per version: a later install is named once more; a step back is not
ki 0.5.2; g="$(kpi inst-a)"; has inst-later "now 0.5.2; this session started with 0.5.0" "$g"
g="$(kpi inst-a)"; lacks inst-later-twice "The kit on disk" "$g"
ki 0.5.1; g="$(kpi inst-a)"; lacks inst-back "The kit on disk" "$g"
g="$(kpi inst-seed)"; has inst-seed "now 0.5.1; this session started with 0.5.0" "$g"  # no record
# a malformed or foreign installed_plugins.json: quiet, then today's in-place read
for bad in 'not json' '[]' '{"plugins": []}' '{"plugins": {"research-kit@m": [{"installPath": 5}]}}' \
  '{"plugins": {"research-kit@m": "x"}}'; do
  printf '%s' "$bad" > "$KD/plugins/installed_plugins.json"; g="$(kpi inst-b 2>&1)"
  lacks "inst-bad $bad" "The kit on disk" "$g"; lacks "inst-bad $bad" "Traceback" "$g"
done
printf '{"version": "0.5.2"}\n' > "$KM/0.5.0/.claude-plugin/plugin.json"
g="$(kpi inst-b)"; has inst-fallback "now 0.5.2; this session started with 0.5.0" "$g"
printf '{"version": "0.5.0"}\n' > "$KM/0.5.0/.claude-plugin/plugin.json"

# DB-183: a versioned-cache session loads the new folder only on a restart: the notice says
# restart (not compact), and a compact does not re-base to the old folder (no repeat)
ksip() { (export CLAUDE_PLUGIN_ROOT="$KM/0.5.0" XDG_CACHE_HOME="$KC" CLAUDE_PROJECT_DIR="$R" CLAUDE_CONFIG_DIR="$KD"
  bash "$H" post <<<"{\"session_id\": \"$1\", \"source\": \"compact\"}" >/dev/null); }
ki 0.5.0; ksi inst-c; ki 0.5.1; g="$(kpi inst-c)"
has inst-restart "now 0.5.1; this session started with 0.5.0" "$g"
has inst-restart "restart the session" "$g"; lacks inst-restart "compact" "$g"
ksip inst-c; g="$(kpi inst-c)"; lacks inst-compact-repeat "The kit on disk" "$g"
# DB-194: /clear starts a new session id (notes/team/exp14-r1-sub1.md: Claude Code issues
# 70606, 53037; the docs do not say). The new conversation never saw the notice: it is told
# once, then no more (one notice per conversation, accepted)
ksi inst-c2 clear; g="$(kpi inst-c2)"
has inst-clear-once "now 0.5.1; this session started with 0.5.0" "$g"; has inst-clear-once "restart the session" "$g"
g="$(kpi inst-c2)"; lacks inst-clear-twice "The kit on disk" "$g"

# DB-182: one entry per scope; take the project entry whose projectPath is the session's project,
# else the user entry (never another project's); never announce a version older than the start
kj() { printf '{"version": 2, "plugins": {"research-kit@m": [%s]}}\n' "$1" > "$KD/plugins/installed_plugins.json"; }
ke() { printf '{"scope": "%s", %s"installPath": "%s/%s", "version": "%s"}' "$1" "${3:+\"projectPath\": \"$3\", }" "$KM" "$2" "$2"; }
kj "$(ke user 0.5.0)"; ksi sc-a
kj "$(ke project 0.4.0 /somewhere/else), $(ke user 0.5.0)"; g="$(kpi sc-a)"
lacks scope-other "The kit on disk" "$g"
kj "$(ke user 0.5.0), $(ke project 0.5.1 "$R")"; g="$(kpi sc-a)"
has scope-mine "now 0.5.1; this session started with 0.5.0" "$g"
kj "$(ke user 0.5.0)"; ksi sc-o; kj "$(ke user 0.4.0)"; g="$(kpi sc-o)"
lacks scope-older "The kit on disk" "$g"
kj "$(ke user 0.5.1)"; g="$(kpi sc-o)"; has scope-older-then "now 0.5.1; this session started with 0.5.0" "$g"
# DB-193: a session in a subfolder of projectPath, or in a linked worktree of its repo (the
# worktree's gitdir names the main .git in commondir), takes that project entry; an exact path
# beats a parent folder, which beats the common git folder; another repo's entry stays out
GM="$(mktemp -d)"; GW="$(mktemp -d)"; GO="$(mktemp -d)"
mkdir -p "$GM/.git/worktrees/wt" "$GM/sub/dir" "$GO/.git"
printf '../..\n' > "$GM/.git/worktrees/wt/commondir"; printf 'gitdir: %s/.git/worktrees/wt\n' "$GM" > "$GW/.git"
kj "$(ke user 0.5.0)"
for s in sub rank; do KPD="$GM/sub/dir" ksi "db193-$s"; done
for s in wt exact other; do KPD="$GW" ksi "db193-$s"; done
kj "$(ke user 0.5.0), $(ke project 0.5.1 "$GM")"
g="$(KPD="$GM/sub/dir" kpi db193-sub)"; has db193-sub "now 0.5.1; this session started with 0.5.0" "$g"
g="$(KPD="$GW" kpi db193-wt)"; has db193-wt "now 0.5.1; this session started with 0.5.0" "$g"
kj "$(ke user 0.5.0), $(ke project 0.5.1 "$GM"), $(ke project 0.5.2 "$GW")"
g="$(KPD="$GW" kpi db193-exact)"; has db193-exact "now 0.5.2; this session started with 0.5.0" "$g"
kj "$(ke user 0.5.0), $(ke project 0.5.2 "$GW"), $(ke project 0.5.1 "$GM")"
g="$(KPD="$GM/sub/dir" kpi db193-rank)"; has db193-rank "now 0.5.1; this session started with 0.5.0" "$g"
kj "$(ke user 0.5.0), $(ke project 0.5.1 "$GO")"
g="$(KPD="$GW" kpi db193-other)"; lacks db193-other "The kit on disk" "$g"
# crit5 B1: a parent folder counts only inside the session's own repo: a nested, separate repo
# (its own .git) and a repo under a plain, non-repo parent folder never take the outer entry
GP="$(mktemp -d)"; mkdir -p "$GM/nested/.git" "$GP/repo/.git"
kj "$(ke user 0.5.0)"; KPD="$GM/nested" ksi db193-nested; KPD="$GP/repo" ksi db193-plain
kj "$(ke user 0.5.0), $(ke project 0.5.1 "$GM"), $(ke project 0.5.2 "$GP")"
g="$(KPD="$GM/nested" kpi db193-nested)"; lacks db193-nested "The kit on disk" "$g"
g="$(KPD="$GP/repo" kpi db193-plain)"; lacks db193-plain "The kit on disk" "$g"
# crit5 m1: of two parent entries the nearest wins, not the first listed
kj "$(ke user 0.5.0)"; KPD="$GM/sub/dir" ksi db193-nearest
kj "$(ke user 0.5.0), $(ke project 0.5.1 "$GM"), $(ke project 0.5.2 "$GM/sub")"
g="$(KPD="$GM/sub/dir" kpi db193-nearest)"; has db193-nearest "now 0.5.2; this session started with 0.5.0" "$g"

# DB-180: session start prunes state files older than 30 days in sessions/, nothing else
KS="$KC/research-kit/sessions"; mkdir -p "$KS"
printf '{}' > "$KS/old-sid.json"; printf '{}' > "$KS/.old-sid.json.1.tmp"; printf '{}' > "$KS/new-sid.json"
printf '{}' > "$KC/research-kit/outside.json"; mkdir -p "$KS/olddir"
touch -t 200001010000 "$KS/old-sid.json" "$KS/.old-sid.json.1.tmp" "$KC/research-kit/outside.json" "$KS/olddir"
ks prune-a
[ -e "$KS/old-sid.json" ] && { echo "FAIL prune: old state file kept"; fail=1; }
[ -e "$KS/.old-sid.json.1.tmp" ] && { echo "FAIL prune: old temp file kept"; fail=1; }
[ -f "$KS/new-sid.json" ] || { echo "FAIL prune: fresh state file removed"; fail=1; }
[ -f "$KS/prune-a.json" ] || { echo "FAIL prune: own state file missing"; fail=1; }
[ -f "$KC/research-kit/outside.json" ] || { echo "FAIL prune: touched a file outside sessions/"; fail=1; }
[ -d "$KS/olddir" ] || { echo "FAIL prune: removed a folder"; fail=1; }
# DB-194: a file that vanishes during the scan (another session pruned it) skips only that
# file, the scan goes on: a-gone.json is removed right before the scan reaches it
KV="$(mktemp -d)"; printf '{}' > "$KV/a-gone.json"; printf '{}' > "$KV/b-old.json"
touch -t 200001010000 "$KV/a-gone.json" "$KV/b-old.json"
python3 -I - "${RK%/*}/hook/main.py" "$KV" <<'EOF'
import importlib.util
import os
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("rk_hook_prune", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
real = os.scandir


class Gone:  # the entries in name order; a-gone.json vanishes right before it is seen
    def __init__(self, p):
        with real(p) as it:
            self.es = sorted(it, key=lambda e: e.name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for e in self.es:
            if e.name == "a-gone.json":
                os.unlink(e.path)
            yield e


mod.os.scandir = Gone
mod.hook.base._prune_kit_states(Path(sys.argv[2]))
EOF
[ -e "$KV/a-gone.json" ] && { echo "FAIL prune-vanish: setup, a-gone.json still there"; fail=1; }
[ -e "$KV/b-old.json" ] && { echo "FAIL prune-vanish: the scan stopped at the vanished file"; fail=1; }

[ -s "$HUNG" ] && echo "note: $(($(wc -c <"$HUNG"))) waits ran out, though ten times as long (test-patient.py)"
[ "$fail" = 0 ] && green=1 && echo "handoff hook tests ok"
exit "$fail"
