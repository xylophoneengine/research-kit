#!/bin/bash
# Self-check for the v0.3 recall wiring in rk's hook module (design 3.7, R10-R12, R14, R15).
# A copy of the core's scripts with a stub recall.py driven by RECALL_STUB stands in for
# the real recall.py; the hooks run that copy's rk.py through RK_BIN (I3, R4). Temp dirs are
# resolved (tmpd): rk names the repo by its real path.
# Prints FAIL lines, exits 1 on any. /bin/bash <suite> tests the hooks under bash 3.2.
# DB-297: every temp folder of this suite lies in $TOP. A green run removes exactly that folder,
# any other keeps it and prints its path. (macOS's mktemp -d ignores TMPDIR: name the place.)
# HOOKS, SCRIPTS, PLUGIN: the code under test; X, native, unixy, runnable: what differs
# on Windows (test_stand_in.py)
SH="$(python3 -I "$(dirname "$0")/../test_stand_in.py" sh)" && eval "$SH" || exit 1
TOP="$(mktemp -d)" && TOP="$(native "$TOP")" || exit 1
readonly TOP; green=""; export HUNG="$TOP/hung"  # PATIENT waits long until something hangs
# Windows, GitHub: programs start slowly: a time limit gets LATE more seconds, a hung rk SW seconds
LATE=0; SW=0.5; [ -z "$X${RK_NO_TIME_LIMITS:-}" ] || { LATE=15; SW=3; }
trap 'if [ -n "$green" ]; then rm -rf -- "$TOP"; else echo "test folder kept: $TOP"; fi' EXIT
mktemp() { command mktemp "$@" "$TOP/tmp.XXXXXXXXXX"; }
fail=0
exec </dev/null
unset CLAUDE_CODE_SESSION_ID RK_SESSION_ID CODEX_THREAD_ID OPENCODE_SESSION_ID VIBE_SESSION RK_VIBE_PID RK_HARNESS RK_RECALL RECALL_STUB
# never `cd "$(mktemp -d)"`: when that fails, bash 3.2 stays in the current folder
tmpd() { local d; d="$(mktemp -d)" && [ -n "$d" ] && native "$(cd "$d" && pwd -P)"; }
bash() { "$BASH" "$@"; }
has() { case "$3" in *"$2"*) ;; *) echo "FAIL $1 lacks: $2"; fail=1;; esac; }
lacks() { case "$3" in *"$2"*) echo "FAIL $1 has: $2"; fail=1;; esac; }
same() { [ "$2" = "$3" ] || { echo "FAIL $1 output differs from today's:"; printf '%s\n--- today:\n%s\n' "$2" "$3" | head -n 20; fail=1; }; }
rc0() { [ "$2" = 0 ] || { echo "FAIL $1 exit $2"; fail=1; }; }
last() { [ "$(printf '%s\n' "$3" | tail -n 1)" = "$2" ] || { echo "FAIL $1 last line is not: $2"; fail=1; }; }
export RK_INDEX_DIR="$(mktemp -d)"   # a real recall.py must never write the user's cache
export XDG_CACHE_HOME="$(mktemp -d)"  # R18 session state: never the user's ~/.cache
export CLAUDE_CONFIG_DIR="$(mktemp -d)"  # D-313: never the user's installed_plugins.json

# the core's scripts, plus recall.py that echoes what it got; RK_BIN runs this copy
P0="$(mktemp -d)"; P="$P0/plugins/research-kit"; mkdir -p "$P" "$P0/src/research_kit"
cp -R "$SCRIPTS" "$P0/src/research_kit/scripts"
S="$P0/src/research_kit/scripts/ledger/search/hook_texts.py"
# it waits long for a slow recall, git or ps (PATIENT); a row about such a limit sets REAL_LIMITS=1
RK_BIN="$P0/rk$X"; export RK_BIN
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$P0/src/research_kit/scripts/rk.py" > "$RK_BIN"; runnable "$RK_BIN"
cat > "$S" <<'EOF'
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

M: str = os.environ.get("RECALL_STUB", "text")
if M == "importfail":
    raise RuntimeError("boom at import")
if M == "slowimport":
    time.sleep(30)


class Shown:
    given: bool = False  # the hook gave it to the function: marks wait for mark()

    def mark(self) -> None:
        p: str = os.environ.get("RECALL_CONFIRM", "")
        if p:
            with open(p, "a", encoding="utf-8") as f:
                f.write(f"confirm {self.given}\n")


def _log(*a: object) -> None:
    p: str = os.environ.get("RECALL_LOG", "")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(" ".join(
                x.as_posix() if isinstance(x, Path) else str(x) for x in a) + "\n")


def _ret(text: str) -> object:
    if M == "raise":
        raise ValueError("boom")
    if M == "garbage":
        return 42
    if M == "print":
        print("GARBAGE-ON-STDOUT")
        sys.stderr.write("Traceback (most recent call last):\n")
        return ""
    if M == "slow":
        time.sleep(30)
    if M == "late":
        time.sleep(1)
    if M == "exit":
        sys.exit(3)
    if M == "long":
        return "\n".join(["- D-1 " + "x" * 90] * 400)
    if M == "empty":
        return ""
    if M == "focus":  # what the real focus prints for a session of a claimed stage
        return (
            "[rk focus] session s1aaaaaa (ledger records)\n"
            "stage: S-1 01-x (claimed by s1aaaaaa)\nrunning (1):\n"
            "- T-1 sr1 1m: first job\nlast: 10:00 add D-1"
        )
    return text


def session_block(
    repo: Path, sid: str, mode: str, budget: int, later: Shown
) -> object:
    later.given = True
    _log("session_block", repo, sid, mode, budget)
    if M == "exact":  # two lines that fill the budget it was given, to the character
        return "[rk focus] STUB exact\n" + "y" * (budget - len("[rk focus] STUB exact\n"))
    return _ret(f"[rk focus] STUB {mode} {sid}")


def pointers(
    repo: Path, sid: str, text: str, kind: str = "prompt", budget: int = 600
) -> object:
    _log("pointers", repo, sid, kind, len(text), budget, text.replace("\n", "|")[:80])
    return _ret(f"[rk recall] STUB {kind}\n- D-1 stub pointer")


def prompt_pointers(
    repo: Path, sid: str, text: str, budget: int, later: Shown
) -> object:
    _log("turn", repo, sid)
    return pointers(repo, sid, text, "prompt", budget) if text else ""


def ask_first(repo: Path, sid: str, budget: int, later: Shown) -> object:
    _log("ask_first", repo, sid, budget)
    return _ret("STUB ask first")


def file_pointers(
    repo: Path, sid: str, path: str, budget: int, later: Shown
) -> object:
    _log("file_pointers", repo, sid, path, budget)
    return _ret(f"[rk recall] {path}: STUB\n- D-1 stub")
EOF
export CLAUDE_PLUGIN_ROOT="$P"
# 0.3.2 (D-421): $H, $LG, $PR run the launcher as the 0.3.1 wrappers were run (a shim adds
# the event: handoff pre|post|start = pre-compact|post-compact|start); the copy's rk runs
# the hook (RK_HOOK_BIN, N1) and stays the inner rk (RK_BIN)
export RK_HOOK_BIN="$RK_BIN" HOME="$(mktemp -d)"; export USERPROFILE="$HOME"  # Windows: the home folder
SHIM="$(mktemp -d)"
printf '#!/bin/bash\ncase "$1" in pre|post) set -- "$1-compact";; esac\nexec "$BASH" "%s" "$@"\n' "$HOOKS/rk-hook.sh" > "$SHIM/handoff-hook.sh"
printf '#!/bin/bash\nexec "$BASH" "%s" pre-tool\n' "$HOOKS/rk-hook.sh" > "$SHIM/ledger-guard.sh"
printf '#!/bin/bash\nexec "$BASH" "%s" prompt\n' "$HOOKS/rk-hook.sh" > "$SHIM/prompt-hook.sh"
H="$SHIM/handoff-hook.sh"; LG="$SHIM/ledger-guard.sh"; PR="$SHIM/prompt-hook.sh"
L="$(mktemp -d)/log"; export RECALL_LOG="$L"
off() { mv "$S" "$S.off"; }   # today: no recall.py
on() { mv "$S.off" "$S"; }

# a ledger with fixed old timestamps (list ages stay put while the suite runs)
R="$(tmpd)"; mkdir -p "$R/pm" "$R/src"
printf '%s\n' '{"ts": "2026-01-01T10:00:00+01:00", "who": "lead", "ev": "add", "id": "T-1", "f": {"type": "task", "title": "first job", "status": "open", "owner": "sr1", "note": "", "links": [], "refs": []}}' > "$R/pm/ledger.jsonl"
export CLAUDE_PROJECT_DIR="$R"
SID='{"session_id": "s1aaaaaa-recall-test", "source": "startup"}'
start() { printf '%s' "$1" | bash "$H" start; }

# ---- HOOKS 1: session start --------------------------------------------------
off; today="$(start "$SID")"; on
has today "rk() " "$today"; has today "T-1" "$today"
: > "$L"; out="$(start "$SID")"; rc0 start-text $?
has start-text "$today" "$out"; last start-text "[rk focus] STUB start s1aaaaaa-recall-test" "$out"
# recall gets what is left of 9,500 after today's block (its characters + the newline)
# and the newline that ends its own text (DB-150): the printed output never exceeds it
want="session_block $R s1aaaaaa-recall-test start $((9500 - ${#today} - 2))"
[ "$(cat "$L")" = "$want" ] || { echo "FAIL start-budget: got '$(cat "$L")', want '$want'"; fail=1; }
for src in resume fork; do
  out="$(start "{\"session_id\": \"s1aaaaaa-recall-test\", \"source\": \"$src\"}")"
  last "start-$src" "[rk focus] STUB start s1aaaaaa-recall-test" "$out"
done
out="$(start '{"session_id": "s1aaaaaa-recall-test", "source": "clear"}')"
last start-clear "[rk focus] STUB clear s1aaaaaa-recall-test" "$out"
out="$(start '{"session_id": "s1aaaaaa-recall-test"}')"
last start-nosource "[rk focus] STUB start s1aaaaaa-recall-test" "$out"
# no session id: the block still asks recall (brief and focus print without one)
out="$(start '{"source": "startup"}')"; last start-nosid "[rk focus] STUB start " "$out"
# no ledger: nothing at all, recall never asked
: > "$L"; out="$(CLAUDE_PROJECT_DIR="$(mktemp -d)" bash "$H" start)"
[ -z "$out" ] || { echo "FAIL start-noledger printed: $out"; fail=1; }
[ -s "$L" ] && { echo "FAIL start-noledger asked recall"; fail=1; }
# R12: whatever recall does, exit 0, no traceback, today's output unchanged
for m in raise garbage print exit importfail empty; do
  out="$(RECALL_STUB=$m start "$SID")"; rc0 "start-$m" $?
  same "start-$m" "$out" "$today"; lacks "start-$m" "Traceback" "$out"
done
# a recall that needs a second is waited for
out="$(RECALL_STUB=late start "$SID")"; last start-late "[rk focus] STUB start s1aaaaaa-recall-test" "$out"
for m in slow slowimport; do
  t0=$SECONDS; out="$(REAL_LIMITS=1 RECALL_STUB=$m start "$SID")"; rc0 "start-$m" $?
  same "start-$m" "$out" "$today"; [ $((SECONDS - t0)) -le $((10 + LATE)) ] || { echo "FAIL start-$m took $((SECONDS - t0)) s"; fail=1; }
done
# DB-131: recall marks what it showed only when the hook confirms it has the text, and
# the hook confirms only a text it prints whole; a call over the wait never confirms
C="$(mktemp -d)/confirm"
: > "$C"; out="$(RECALL_CONFIRM="$C" start "$SID")"; rc0 confirm $?
[ "$(cat "$C")" = "confirm True" ] || { echo "FAIL confirm-text: got '$(cat "$C")'"; fail=1; }
for m in raise garbage print exit empty long; do
  : > "$C"; out="$(RECALL_CONFIRM="$C" RECALL_STUB=$m start "$SID")"
  case $m in
    empty|print) want="confirm True";;   # nothing to say: nothing is held back either
    *) want="";;
  esac
  [ "$(cat "$C")" = "$want" ] || { echo "FAIL confirm-$m: got '$(cat "$C")', want '$want'"; fail=1; }
done
: > "$C"; t0=$SECONDS; out="$(REAL_LIMITS=1 RK_RECALL_WAIT=0.3 RECALL_CONFIRM="$C" RECALL_STUB=slow start "$SID")"
[ -s "$C" ] && { echo "FAIL confirm-slow: confirmed a call that was abandoned"; fail=1; }
[ $((SECONDS - t0)) -le $((2 + LATE)) ] || { echo "FAIL confirm-slow waited $((SECONDS - t0)) s"; fail=1; }
# DB-149: RK_RECALL_WAIT that is no finite positive number is ignored (3 s): the hook
# exits 0, prints today's block and the session block
for v in nan inf -inf -1 0 abc ""; do
  out="$(RK_RECALL_WAIT="$v" start "$SID")"; rc0 "wait-$v" $?
  has "wait-$v" "$today" "$out"; last "wait-$v" "[rk focus] STUB start s1aaaaaa-recall-test" "$out"
done
# DB-150: a text that fills the budget recall was given is printed whole (the printed
# newline counted, the output within 9,500) and confirmed
: > "$C"; out="$(RECALL_CONFIRM="$C" RECALL_STUB=exact start "$SID")"; rc0 exact $?
has exact "$today" "$out"; has exact "[rk focus] STUB exact" "$out"
n="$(printf '%s\n' "$out" | wc -m | tr -d ' ')"
[ "$n" -le 9500 ] || { echo "FAIL exact: $n characters"; fail=1; }
[ "$(printf '%s\n' "$out" | tail -n 1 | cut -c1-3)" = yyy ] || { echo "FAIL exact: the last line was cut"; fail=1; }
[ "$(cat "$C")" = "confirm True" ] || { echo "FAIL exact: got '$(cat "$C")', want a confirm"; fail=1; }
# R10: one hook output stays under the ceiling even when recall overshoots its budget
out="$(RECALL_STUB=long start "$SID")"; n="$(printf '%s\n' "$out" | wc -m | tr -d ' ')"
[ "$n" -le 9500 ] || { echo "FAIL start-long: $n characters"; fail=1; }
has start-long "$today" "$out"; has start-long "- D-1 xxx" "$out"
# a ledger of garbage bytes: exit 0, no traceback
G="$(mktemp -d)"; mkdir -p "$G/pm"; printf '\377\376garbage\n{not json\n' > "$G/pm/ledger.jsonl"
out="$(CLAUDE_PROJECT_DIR="$G" RECALL_STUB=raise bash "$H" start 2>&1)"; rc0 start-garbage-ledger $?
lacks start-garbage-ledger "Traceback" "$out"

# ---- HOOKS 4: after a compaction -------------------------------------------
off; today="$(printf '%s' "$SID" | bash "$H" post)"; on
has post-today "[surviving-compaction]" "$today"
: > "$L"; out="$(printf '%s' "$SID" | bash "$H" post)"; rc0 post-text $?
has post-text "$today" "$out"; last post-text "[rk focus] STUB compact s1aaaaaa-recall-test" "$out"
want="session_block $R s1aaaaaa-recall-test compact $((9500 - ${#today} - 2))"
[ "$(cat "$L")" = "$want" ] || { echo "FAIL post-budget: got '$(cat "$L")', want '$want'"; fail=1; }
for m in raise garbage print exit; do
  out="$(printf '%s' "$SID" | RECALL_STUB=$m bash "$H" post)"; rc0 "post-$m" $?
  same "post-$m" "$out" "$today"
done
# pre is untouched by recall
: > "$L"; printf '%s' "$SID" | bash "$H" pre >/dev/null; [ -s "$L" ] && { echo "FAIL pre asked recall"; fail=1; }
# DB-129 / DB-130: a running task and the stage are named once. T-1 runs and the focus
# block lists it, T-2 runs and the focus block does not: T-1 leaves the open list and
# the newest entries (today's block), T-2 stays; the stage is named by today's `stage:`
# line, not again by the focus block
R2="$(mktemp -d)"; mkdir -p "$R2/pm"; : > "$R2/pm/ledger.jsonl"
python3 -I "$SCRIPTS/rk.py" add decision go --owner user --desc d --then nothing:d --because d --repo "$R2" >/dev/null
CLAUDE_CODE_SESSION_ID=s1aaaaaa-recall-test python3 -I "$SCRIPTS/rk.py" add stage paper-x --open --desc d --why d --why-by agent --from D-1 --repo "$R2" >/dev/null || { echo "FAIL once-setup: no stage"; fail=1; }
for n in 1 2; do
  printf '%s\n' "{\"ts\": \"2026-01-01T10:0$n:00+01:00\", \"who\": \"lead\", \"ev\": \"add\", \"id\": \"T-$n\", \"f\": {\"type\": \"task\", \"title\": \"job $n\", \"status\": \"running\", \"owner\": \"sr$n\", \"note\": \"\", \"links\": [], \"refs\": []}}"
done >> "$R2/pm/ledger.jsonl"
for m in post start; do
  off; plain="$(printf '%s' "$SID" | CLAUDE_PROJECT_DIR="$R2" bash "$H" $m)"; on
  [ "$(printf '%s\n' "$plain" | grep -c '^T-1 \|^T-2 ')" = 2 ] || { echo "FAIL once-$m: today's list lacks the rows: $plain"; fail=1; }
  out="$(printf '%s' "$SID" | CLAUDE_PROJECT_DIR="$R2" RECALL_STUB=focus bash "$H" $m)"; rc0 "once-$m" $?
  [ "$(printf '%s\n' "$out" | grep -c 'T-1')" = 1 ] || { echo "FAIL once-$m: T-1 is not named once: $out"; fail=1; }
  [ "$(printf '%s\n' "$out" | grep -c '^T-2 ')" = 1 ] || { echo "FAIL once-$m: T-2 left the list: $out"; fail=1; }
  has "once-$m" "- T-1 sr1 1m: first job" "$out"
  [ "$(printf '%s\n' "$out" | grep -c '^stage: ')" = 1 ] || { echo "FAIL once-$m: the stage is named more than once: $out"; fail=1; }
  last "once-$m" "last: 10:00 add D-1" "$out"
done
# recall says nothing or fails: today's block is whole (R12)
out="$(printf '%s' "$SID" | CLAUDE_PROJECT_DIR="$R2" RECALL_STUB=raise bash "$H" post)"
same once-raise "$out" "$(off; printf '%s' "$SID" | CLAUDE_PROJECT_DIR="$R2" bash "$H" post; on)"

# ---- HOOKS 2: prompt pointers ----------------------------------------------
pin() { printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", \"prompt\": \"$1\"$2}" | bash "$PR"; }
Q="which decisions bear on the ledger split per stage?"
: > "$L"; out="$(pin "$Q")"; rc0 prompt-text $?
[ "$(printf '%s\n' "$out" | head -n 1)" = "[rk recall] STUB prompt" ] || { echo "FAIL prompt-text header: $out"; fail=1; }
[ "$(printf '%s\n' "$out" | grep -c '^- D-')" -le 3 ] || { echo "FAIL prompt-text: more than 3 pointer lines"; fail=1; }
has prompt-text "pointers $R s1aaaaaa-recall-test prompt ${#Q} 599" "$(cat "$L")"
# v2 3.7 (c): a slash-command prompt is looked up too (I-1: /research-kit:rk-sync)
: > "$L"; out="$(pin "/research-kit:rk-sync")"; has prompt-slash "[rk recall] STUB prompt" "$out"
has prompt-slash "pointers $R s1aaaaaa-recall-test prompt 21 599" "$(cat "$L")"
# a kit skill is looked up however short, in the form of each tool; other short text is
# not, it only marks the turn (D-640), and not under Codex, which never asks for the mark
for c in /rk-sync @rk-sync '$rk-sync'; do
  : > "$L"; out="$(pin "$c")"; has "prompt-short $c" "[rk recall] STUB prompt" "$out"
  has "prompt-short $c" "pointers $R s1aaaaaa-recall-test prompt 8 599" "$(cat "$L")"
done
for c in /compact @a.md '$HOME' @rk-a.md yes "ok thanks"; do
  : > "$L"; out="$(pin "$c")"; [ -z "$out" ] || { echo "FAIL prompt-short '$c' printed: $out"; fail=1; }
  [ "$(cat "$L")" = "turn $R s1aaaaaa-recall-test" ] || { echo "FAIL prompt-short '$c': $(cat "$L")"; fail=1; }
  : > "$L"; RK_HARNESS=codex pin "$c" >/dev/null; [ -s "$L" ] && { echo "FAIL prompt-short codex: '$c' reached rk"; fail=1; }
done
# D-640: what another agent or the tool itself wrote is no message of the user: no lookup,
# no turn. Each form as the tool writes it; the same words typed by the user count
AM='Another Claude session sent a message:\n<agent-message from=\"sr1\">\nwhich decisions bear on the ledger split?\n</agent-message>'
for c in "$AM" '<agent-message from=\"sr1\">\nwhich decisions bear on the ledger split?' \
  'Another Claude session sent a message while you were working:\n<cross-session-message from=\"x\">\nthe ledger split' \
  'A peer session sent a message while you were working:\n<agent-message from=\"x\">\nthe ledger split' \
  '<teammate-message teammate_id=\"sr1\">\nwhich decisions bear on the ledger split?' \
  '<task-notification>\n<task-id>b1</task-id>\n<summary>the ledger split is done</summary>' \
  '[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated background-task event' \
  'Your claude.ai usage limit has reset. Continue the task you were working on' \
  '<session_message from_session_id=\"child-1\">\nthe ledger split' '' '  '; do
  : > "$L"; out="$(pin "$c")"; rc0 "prompt-other $c" $?
  [ -z "$out" ] || { echo "FAIL prompt-other '$c' printed: $out"; fail=1; }
  [ -s "$L" ] && { echo "FAIL prompt-other '$c' reached recall: $(cat "$L")"; fail=1; }
done
for c in 'Another Claude session sent a message: what did it want of the ledger?' \
  'why does <agent-message from=\"sr1\"> stand in the ledger?' '<pasted_content>the ledger split</pasted_content>' \
  '<command-message>rk-sync</command-message>'; do
  : > "$L"; out="$(pin "$c")"; has "prompt-user $c" "[rk recall] STUB prompt" "$out"
  has "prompt-user $c" "turn $R s1aaaaaa-recall-test" "$(cat "$L")"
done
# hunt finding 3: a session started in a subfolder of the repo looks up the repo's ledger
mkdir -p "$R/paper"; : > "$L"; out="$(CLAUDE_PROJECT_DIR="$R/paper" pin "$Q")"
has prompt-subfolder "[rk recall] STUB prompt" "$out"
has prompt-subfolder "pointers $R s1aaaaaa-recall-test prompt ${#Q} 599" "$(cat "$L")"
# DB-218, D-399: a pane teammate: agent_type, no agent_id, and its Claude Code process
# (CLAUDE_PID, counted while CLAUDE_CODE_SESSION_ID is the input's session_id) was started
# with --team-name. A lead started with --agent has agent_type too, never that flag.
fake() { # fake <args>: pid of a process whose command line holds the args
  python3 -c 'import time; time.sleep(600)' fake-claude "$@" </dev/null >/dev/null 2>&1 &
  local p=$! i=0
  while [ $i -lt 600 ] && ! grep -q -e "$1" <<<"$(ps -o args= -p "$p")"; do sleep 0.1; i=$((i + 1)); done
  echo "$p"
}
if [ -n "$X" ]; then
  TP=""; LP=""
  echo "left out: 3 pane teammate rows (Windows has no ps that shows a command line)"
else
  TP="$(fake --team-name t --agent-id m@t)"; LP="$(fake --agent general-purpose)"
fi
MATE=', "agent_type": "general-purpose"'
out="$(CLAUDE_PID="$LP" CLAUDE_CODE_SESSION_ID=s1aaaaaa-recall-test pin "$Q" "$MATE")"
[ -n "$out" ] || { echo "FAIL prompt-agent-lead printed nothing"; fail=1; }
# skip rules of 3.7 (c): no lookup at all, no turn
: > "$L"
out="$(pin yes ', "agent_id": "a1"')"; [ -z "$out" ] || { echo "FAIL prompt-agent-short printed: $out"; fail=1; }
out="$(pin "$Q" ', "agent_id": "a1"')"; [ -z "$out" ] || { echo "FAIL prompt-agent printed: $out"; fail=1; }
[ -n "$X" ] || out="$(CLAUDE_PID="$TP" CLAUDE_CODE_SESSION_ID=s1aaaaaa-recall-test pin "$Q" "$MATE")"
[ -z "$out" ] || { echo "FAIL prompt-pane-teammate printed: $out"; fail=1; }
out="$(printf '%s' "{\"prompt\": \"$Q\"}" | bash "$PR")"; [ -z "$out" ] || { echo "FAIL prompt-nosid printed: $out"; fail=1; }
out="$(RK_RECALL=off pin "$Q")"; [ -z "$out" ] || { echo "FAIL prompt-RK_RECALL=off printed: $out"; fail=1; }
printf '{"recall": "off"}\n' > "$R/pm/config.json"
out="$(pin "$Q")"; [ -z "$out" ] || { echo "FAIL prompt-config-off printed: $out"; fail=1; }
mv "$R/pm/config.json" "$R/pm/config.off"
out="$(CLAUDE_PROJECT_DIR="$(mktemp -d)" pin "$Q")"; [ -z "$out" ] || { echo "FAIL prompt-noledger printed: $out"; fail=1; }
[ -s "$L" ] && { echo "FAIL prompt-skip asked recall: $(cat "$L")"; fail=1; }
# only the first 2,000 characters are read
long="$(printf '%02500d' 0)"; : > "$L"; pin "look at $long" >/dev/null
has prompt-2000 "pointers $R s1aaaaaa-recall-test prompt 2000 599" "$(cat "$L")"
# the compact announcement keeps its line, first; the pointers follow
out="$(pin "get ready for compact, then check the ledger split")"
[ "$(printf '%s\n' "$out" | head -n 1)" = '[surviving-compaction] The user announced a compact. Before anything else, invoke the Skill tool with skill "research-kit:surviving-compaction" and run its Prepare steps.' ] ||
  { echo "FAIL prompt-compact: first line is not today's: $out"; fail=1; }
has prompt-compact "[rk recall] STUB" "$out"
for m in raise garbage print exit slow importfail; do
  out="$(REAL_LIMITS=1 RECALL_STUB=$m pin "$Q")"; rc0 "prompt-$m" $?
  [ -z "$out" ] || { echo "FAIL prompt-$m printed: $out"; fail=1; }
done

# ---- HOOKS 3: file pointers on Edit / Write / MultiEdit ---------------------
edit() { printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", \"cwd\": \"$R\", \"tool_name\": \"$1\", \"tool_input\": {\"file_path\": \"$2\"}$3}" | bash "$LG"; }
ctx() { printf '%s' "$1" | python3 -I -c 'import json, sys; d = json.loads(sys.stdin.read())["hookSpecificOutput"]; assert "permissionDecision" not in d, d; assert d["hookEventName"] == "PreToolUse"; print(d["additionalContext"])' 2>/dev/null; }
for t in Edit Write MultiEdit; do
  : > "$L"; out="$(edit $t "$R/src/a.py")"; rc0 "file-$t" $?
  [ "$(printf '%s\n' "$out" | wc -l | tr -d ' ')" = 1 ] || { echo "FAIL file-$t: not one line: $out"; fail=1; }
  has "file-$t" "[rk recall] src/a.py: STUB" "$(ctx "$out")"
  has "file-$t" "file_pointers $R s1aaaaaa-recall-test src/a.py 499" "$(cat "$L")"
done
out="$(edit Edit "src/b.py")"; has file-relative "[rk recall] src/b.py: STUB" "$(ctx "$out")"
# 0.3.4 T4: opencode's edit names the file by "path"; it gets the same pointer as Edit
: > "$L"; out="$(printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", \"cwd\": \"$R\", \"tool_name\": \"edit\", \"tool_input\": {\"path\": \"$R/src/a.py\", \"oldString\": \"a\", \"newString\": \"b\"}}" | RK_HARNESS=opencode bash "$LG")"
has file-opencode "[rk recall] src/a.py: STUB" "$(ctx "$out")"
has file-opencode "file_pointers $R s1aaaaaa-recall-test src/a.py 499" "$(cat "$L")"
: > "$L"
out="$(edit Edit "/etc/hosts")"; [ -z "$out" ] || { echo "FAIL file-outside printed: $out"; fail=1; }
out="$(edit Edit "$R/src/a.py" ', "agent_id": "a1"')"; [ -z "$out" ] || { echo "FAIL file-agent printed: $out"; fail=1; }
[ -n "$X" ] || out="$(CLAUDE_PID="$TP" CLAUDE_CODE_SESSION_ID=s1aaaaaa-recall-test edit Edit "$R/src/a.py" "$MATE")"
[ -z "$out" ] || { echo "FAIL file-pane-teammate printed: $out"; fail=1; }
out="$(printf '%s' "{\"cwd\": \"$R\", \"tool_name\": \"Edit\", \"tool_input\": {\"file_path\": \"$R/src/a.py\"}}" | bash "$LG")"
[ -z "$out" ] || { echo "FAIL file-nosid printed: $out"; fail=1; }
out="$(RK_RECALL=off edit Edit "$R/src/a.py")"; [ -z "$out" ] || { echo "FAIL file-RK_RECALL=off printed: $out"; fail=1; }
[ -s "$L" ] && { echo "FAIL file-skip asked recall: $(cat "$L")"; fail=1; }
for m in raise garbage print exit slow empty; do
  out="$(REAL_LIMITS=1 RECALL_STUB=$m edit Edit "$R/src/a.py")"; rc0 "file-$m" $?
  [ -z "$out" ] || { echo "FAIL file-$m printed: $out"; fail=1; }
done
# the three deny branches: byte-equal to today's text, and recall is never asked
for f in pm/ledger.jsonl pm/inbox.jsonl pm/stages/01-x/LEDGER.md; do
  off; today="$(edit Write "$R/$f")"; on
  : > "$L"; out="$(edit Write "$R/$f")"
  has "deny-$f" '"permissionDecision": "deny"' "$out"; same "deny-$f" "$out" "$today"
  [ -s "$L" ] && { echo "FAIL deny-$f asked recall"; fail=1; }
done
# other tools: no pointer
out="$(printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", \"tool_name\": \"Agent\", \"tool_input\": {\"prompt\": \"look at src/a.py\"}}" | bash "$LG")"
[ -z "$out" ] || { echo "FAIL file-agent-tool printed: $out"; fail=1; }

# ---- HOOKS 3 (v2 3.7 d): a question to the user -----------------------------
ASK='"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": "sync the repo rule files now or at stage close?", "header": "Sync", "options": [{"label": "now", "description": "before phase 2"}, {"label": "at close"}]}]}'
ask() { printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", $ASK$1}" | bash "$LG"; }
reason() { printf '%s' "$1" | python3 -I -c 'import json, sys; d = json.loads(sys.stdin.read())["hookSpecificOutput"]; assert d["permissionDecision"] == "deny", d; print(d["permissionDecisionReason"], end="")' 2>/dev/null; }
# D-640: what recall's ask_first says is the reason of a refusal; its '' lets the call pass
: > "$L"; out="$(ask)"; rc0 ask-stop $?
[ "$(printf '%s\n' "$out" | wc -l | tr -d ' ')" = 1 ] || { echo "FAIL ask-stop: not one line: $out"; fail=1; }
[ "$(reason "$out")" = "STUB ask first" ] || { echo "FAIL ask-stop: $out"; fail=1; }
[ "$(cat "$L")" = "ask_first $R s1aaaaaa-recall-test 599" ] || { echo "FAIL ask-stop asked: $(cat "$L")"; fail=1; }
# 0.3.4 T4: opencode's question tool is held to the same rule as AskUserQuestion
OCASK="${ASK/AskUserQuestion/question}"
oask() { printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", \"cwd\": \"$R\", $OCASK}" | RK_HARNESS=opencode bash "$LG"; }
[ "$(reason "$(oask)")" = "STUB ask first" ] || { echo "FAIL ask-opencode: $(oask)"; fail=1; }
# the id rk gets in the agent's shell: the tool's own variable is the session's there, one
# read before it (SID_CHAIN) stays what it is; the same id is no other session
[ -n "$(CLAUDE_CODE_SESSION_ID=other ask)" ] || { echo "FAIL ask-own-id: not refused"; fail=1; }
[ -n "$(RK_SESSION_ID=s1aaaaaa-recall-test ask)" ] || { echo "FAIL ask-same-id: not refused"; fail=1; }
[ -n "$(OPENCODE_SESSION_ID=other CODEX_THREAD_ID=other oask)" ] || { echo "FAIL ask-opencode-own-id: not refused"; fail=1; }
# skips: a teammate, no session id, recall off, a search that would count for another
# session; failures: nothing, exit 0
: > "$L"
for v in RK_SESSION_ID OPENCODE_SESSION_ID CODEX_THREAD_ID; do
  out="$(export $v=other; ask)"; [ -z "$out" ] || { echo "FAIL ask-other-id $v printed: $out"; fail=1; }
done
out="$(RK_SESSION_ID=other oask)"; [ -z "$out" ] || { echo "FAIL ask-opencode-other-id printed: $out"; fail=1; }
out="$(ask ', "agent_id": "a1"')"; [ -z "$out" ] || { echo "FAIL ask-agent printed: $out"; fail=1; }
[ -n "$X" ] || out="$(CLAUDE_PID="$TP" CLAUDE_CODE_SESSION_ID=s1aaaaaa-recall-test ask "$MATE")"
[ -z "$out" ] || { echo "FAIL ask-pane-teammate printed: $out"; fail=1; }
out="$(printf '%s' "{$ASK}" | bash "$LG")"; [ -z "$out" ] || { echo "FAIL ask-nosid printed: $out"; fail=1; }
out="$(RK_RECALL=off ask)"; [ -z "$out" ] || { echo "FAIL ask-RK_RECALL=off printed: $out"; fail=1; }
[ -s "$L" ] && { echo "FAIL ask-skip asked recall: $(cat "$L")"; fail=1; }
for m in raise garbage print exit slow empty importfail; do
  out="$(REAL_LIMITS=1 RECALL_STUB=$m ask)"; rc0 "ask-$m" $?
  [ -z "$out" ] || { echo "FAIL ask-$m printed: $out"; fail=1; }
done
# the same with the real recall.py, from message to question
RR="$P0/rk-real$X"; E="$P0/e2e"; mkdir -p "$E/pm"
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$SCRIPTS/rk.py" > "$RR"; runnable "$RR"
printf '%s\n' '{"ts": "2026-01-01T10:00:00+01:00", "who": "user", "ev": "add", "id": "D-1", "f": {"type": "decision", "title": "rule files are synced at stage close", "status": "done", "owner": "user", "note": "", "links": [], "refs": []}}' > "$E/pm/ledger.jsonl"
real() { RK_BIN="$RR" RK_HOOK_BIN="$RR" CLAUDE_PROJECT_DIR="$E" "$@"; }
rfind() { CLAUDE_CODE_SESSION_ID="$1" "$RR" find rule files --repo "$E" >/dev/null || { echo "FAIL ask-real: rk find"; fail=1; }; }
passes() { local out; out="$(real ask "$2")"; [ -z "$out" ] || { echo "FAIL ask-real $1: refused: $out"; fail=1; }; }
stops() { has "ask-real $1" "The user has NOT seen this question:" "$(reason "$(real ask)")"; }
passes "no message seen"
out="$(real pin yes)"; [ -z "$out" ] || { echo "FAIL ask-real: 'yes' printed: $out"; fail=1; }
passes "a teammate" ', "agent_id": "a1"'
stops "after yes"; passes "asked again"; passes "a second question of the turn"
real pin go; rfind s1aaaaaa-recall-test; passes "after rk find"; passes "the next question"
real pin "$AM"; passes "a message of another agent starts no turn"
real pin go; rfind other-session; stops "another session searched"
real pin go; real pin "$AM"; stops "a report came in between"
# DB-173: a file path and a prompt reach rk on stdin, never in its argv. On
# Windows RK_BIN may be a batch file (the scenario runner's rk.cmd) and cmd.exe reparses
# its arguments (& % ^ ! ( )); an RK_BIN that logs its argv stands in for that shim.
AV="$(mktemp -d)"
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >>"%s/argv"\nexec "%s" "$@"\n' "$AV" "$RK_BIN" >"$AV/rk$X"
runnable "$AV/rk$X"
odd='src/a&b %PATH% ^!(x).py'
: > "$L"; out="$(RK_BIN="$AV/rk$X" edit Edit "$R/$odd")"; rc0 file-odd $?
has file-odd "[rk recall] $odd: STUB" "$(ctx "$out")"
has file-odd "file_pointers $R s1aaaaaa-recall-test $odd 499" "$(cat "$L")"
RK_BIN="$AV/rk$X" pin "$Q & 100% ^done" >/dev/null; RK_BIN="$AV/rk$X" ask >/dev/null
has argv-calls "pointers --kind file" "$(cat "$AV/argv")"
has argv-calls "pointers --kind prompt" "$(cat "$AV/argv")"
has argv-calls "pointers --kind ask" "$(cat "$AV/argv")"
bad="$(grep -v -E '^[A-Za-z0-9 _.-]*$' "$AV/argv")"
[ -z "$bad" ] || { echo "FAIL rk argv holds text a batch file would reparse: $bad"; fail=1; }
# crit1 F2: a session in a linked worktree without its own pm/ (pm local only): recall gets
# the main checkout, which holds the ledger; a file path stays relative to the worktree
M="$(tmpd)"; WT="$(tmpd)"; mkdir -p "$M/pm" "$M/.git/worktrees/wt" "$WT/src"
cp "$R/pm/ledger.jsonl" "$M/pm/ledger.jsonl"; printf 'gitdir: %s/.git/worktrees/wt\n' "$M" > "$WT/.git"
: > "$L"; out="$(CLAUDE_PROJECT_DIR="$WT" start "$SID")"
last wt-start "[rk focus] STUB start s1aaaaaa-recall-test" "$out"; has wt-start "session_block $M s1aaaaaa-recall-test start" "$(cat "$L")"
: > "$L"; out="$(CLAUDE_PROJECT_DIR="$WT" pin "$Q")"
has wt-prompt "[rk recall] STUB prompt" "$out"; has wt-prompt "pointers $M s1aaaaaa-recall-test prompt" "$(cat "$L")"
: > "$L"; out="$(printf '%s' "{\"session_id\": \"s1aaaaaa-recall-test\", \"cwd\": \"$WT\", \"tool_name\": \"Edit\", \"tool_input\": {\"file_path\": \"$WT/src/a.py\"}}" | CLAUDE_PROJECT_DIR="$WT" bash "$LG")"
has wt-file "[rk recall] src/a.py: STUB" "$(ctx "$out")"; has wt-file "file_pointers $M s1aaaaaa-recall-test src/a.py 499" "$(cat "$L")"
: > "$L"; out="$(CLAUDE_PROJECT_DIR="$WT" ask)"
has wt-ask "STUB ask first" "$(reason "$out")"; has wt-ask "ask_first $M s1aaaaaa-recall-test" "$(cat "$L")"
: > "$L"; out="$(printf '%s' "$SID" | CLAUDE_PROJECT_DIR="$WT" bash "$H" post)"
last wt-post "[rk focus] STUB compact s1aaaaaa-recall-test" "$out"; has wt-post "session_block $M " "$(cat "$L")"
printf '{"recall": "off"}\n' > "$M/pm/config.json"   # the switch lives in the main checkout's pm/
out="$(CLAUDE_PROJECT_DIR="$WT" pin "$Q")"; [ -z "$out" ] || { echo "FAIL wt-config-off printed: $out"; fail=1; }
# R9: an rk that outlives the wait: the hook prints nothing, ends the child, exits 0
SL="$(mktemp -d)"; printf '#!/bin/sh\necho $$ > "%s/pid"\nexec sleep 30\n' "$SL" > "$SL/rk$X"; runnable "$SL/rk$X"
for h in pin edit ask; do
  : > "$SL/pid"; t0=$SECONDS
  case $h in
    pin) out="$(REAL_LIMITS=1 RK_BIN="$SL/rk$X" RK_RECALL_WAIT=$SW pin "$Q")";;
    edit) out="$(REAL_LIMITS=1 RK_BIN="$SL/rk$X" RK_RECALL_WAIT=$SW edit Edit "$R/src/a.py")";;
    ask) out="$(REAL_LIMITS=1 RK_BIN="$SL/rk$X" RK_RECALL_WAIT=$SW ask)";;
  esac
  rc0 "slow-rk-$h" $?; [ -z "$out" ] || { echo "FAIL slow-rk-$h printed: $out"; fail=1; }
  [ $((SECONDS - t0)) -le $((3 + LATE)) ] || { echo "FAIL slow-rk-$h took $((SECONDS - t0)) s"; fail=1; }
  pid="$(cat "$SL/pid")"; [ -n "$pid" ] || { echo "FAIL slow-rk-$h: rk was not run"; fail=1; }
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && { echo "FAIL slow-rk-$h: the child still runs"; fail=1; kill "$pid"; }
done
# crit1 m2 / blind9 F2: the hook waits one second longer than rk's own recall wait, so
# rk's cut decides: an rk that answers after RK_RECALL_WAIT is still read. With PATIENT
# the wait is 0.1 s and the second more 10 s: 1.1 s is surely too late for the one and in
# time for both
LT="$(mktemp -d)"; printf '#!/bin/sh\nsleep 1.1\necho "[rk recall] late but in time"\n' > "$LT/rk$X"; runnable "$LT/rk$X"
out="$(HUNG= RK_BIN="$LT/rk$X" RK_RECALL_WAIT=0.01 pin "$Q")"; rc0 late-rk $?
has late-rk "[rk recall] late but in time" "$out"
# R5 / R6: rk missing: no pointers; AskUserQuestion stays silent (no decision, nothing
# added), an Edit or Write is refused (D-537); the prompt hook says only the install line
NOHOME="$(mktemp -d)"; NORKPATH=""; oifs=$IFS; IFS=:
for d in $PATH; do [ -x "$d/rk" ] || NORKPATH="${NORKPATH:+$NORKPATH:}$d"; done; IFS=$oifs
for h in edit-Edit edit-Write ask pin; do
  case $h in  # 0.3.2: no RK_HOOK_BIN either (the launcher runs without any rk)
    edit-*) out="$(unset RK_HOOK_BIN; RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NORKPATH" edit "${h#edit-}" "$R/src/a.py")";;
    ask) out="$(unset RK_HOOK_BIN; RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NORKPATH" ask)";;
    pin) out="$(unset RK_HOOK_BIN; RK_BIN=/nonexistent HOME="$NOHOME" PATH="$NORKPATH" pin "$Q")";;
  esac
  rc0 "missing-$h" $?
  case $h in
    pin) lacks missing-pin "[rk recall]" "$out"; has missing-pin '"systemMessage": "[research-kit] rk is not installed' "$out";;
    edit-*) has "missing-$h" '"permissionDecision": "deny"' "$out"; lacks "missing-$h" "[rk recall]" "$out";;
    *) [ -z "$out" ] || { echo "FAIL missing-$h printed: $out"; fail=1; };;
  esac
done
# hooks.json: the ledger guard sees AskUserQuestion; a forked session gets the start block
J="$(cat "$HOOKS/hooks.json")"
has hooks-json '"matcher": "Agent|SendMessage|Edit|Write|MultiEdit|AskUserQuestion"' "$J"
has hooks-json '"matcher": "startup|resume|clear|fork"' "$J"
kill "$TP" "$LP" 2>/dev/null

[ -s "$HUNG" ] && echo "note: $(($(wc -c <"$HUNG"))) waits ran out, though ten times as long (test-patient.py)"
[ "$fail" = 0 ] && green=1 && echo "recall hook tests ok"
exit "$fail"
