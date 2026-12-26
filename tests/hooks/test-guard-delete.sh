#!/bin/bash
# Self-check for the delete guard (rk hook pre-tool through the launcher rk-hook.sh):
# t <deny|ask|none> '<command>' (main thread),
# ta <deny|ask|none> '<command>' (subagent: hook input carries agent_id; pins the delete, ledger
# and waste rules), tm <deny|none> '<command>' (subagent: pins the teammate rule M too).
# Prints FAIL lines, exits 1 on any. The rows of these helpers (and of tp, tpa) are answered
# by one Python process (test-guard-server.py, T-584); `both` in front of a row sends it
# through the whole chain (jq, bash, launcher, rk, jq) too, and both must say the same.
# DB-297: every temp folder of this suite lies in $TOP. A green run removes exactly that folder,
# any other keeps it and prints its path. (macOS's mktemp -d ignores TMPDIR: name the place.)
# HOOKS, SCRIPTS, PLUGIN: the code under test; X, native, unixy, runnable: what differs
# on Windows (test_stand_in.py)
SH="$(python3 -I "$(dirname "$0")/../test_stand_in.py" sh)" && eval "$SH" || exit 1
TOP="$(mktemp -d)" && TOP="$(native "$TOP")" || exit 1
readonly TOP; green=""; export HUNG="$TOP/hung"  # PATIENT waits long until something hangs
trap 'if [ -n "$green" ]; then rm -rf -- "$TOP"; else echo "test folder kept: $TOP"; fi' EXIT
mktemp() { command mktemp "$@" "$TOP/tmp.XXXXXXXXXX"; }
# 0.3.2 (D-421): $G is the launcher entered as the 0.3.1 wrapper was (a shim adds the event);
# the rk under test runs the hook (RK_HOOK_BIN, N1), RK_BIN stays the fake inner rk below.
# It waits long for a slow git or ps (PATIENT); a row about such a limit sets REAL_LIMITS=1
G="$(mktemp -d)/guard-delete.sh"
printf '#!/bin/bash\nexec "$BASH" "%s" pre-tool\n' "$HOOKS/rk-hook.sh" > "$G"
export RK_HOOK_BIN="$(mktemp -d)/rk"
printf '#!/bin/sh\nexec "%s" -I "%s" "%s" "$@"\n' "$(command -v python3)" "$PATIENT" "$SCRIPTS/rk.py" > "$RK_HOOK_BIN"
chmod +x "$RK_HOOK_BIN"
export HOME="$(mktemp -d)" XDG_CACHE_HOME="$(mktemp -d)"
export USERPROFILE="$HOME" MSYS2_ENV_CONV_EXCL=CLAUDE_PLUGIN_ROOT  # Windows: the home folder; /PLUG stays /PLUG
unset CLAUDE_CODE_SESSION_ID RK_SESSION_ID CODEX_THREAD_ID OPENCODE_SESSION_ID VIBE_SESSION RK_VIBE_PID RK_HARNESS
export CLAUDE_PLUGIN_ROOT=/PLUG
W=/PLUG/skills/waste/waste.sh
# the waste.sh the rk under test ships, the path its delete reason names (W5, D-427)
WP="$(native "$(cd "$SCRIPTS/../tools" && pwd -P)")/waste.sh"
[ -z "$X" ] || WP="'${WP//\//\\}'"  # as Python writes and quotes it
# the ledger rule (hunt finding 6) reads the project folder: a scratch repo, never the caller's
export CLAUDE_PROJECT_DIR="$(mktemp -d)"; mkdir -p "$CLAUDE_PROJECT_DIR/pm" && : > "$CLAUDE_PROJECT_DIR/pm/ledger.jsonl"
# an installed rk (I3; the guard only looks it up): hermetic, never the caller's rk; rk missing: R5 block at the end
export RK_BIN="$(mktemp -d)/rk"; printf '#!/bin/sh\n' > "$RK_BIN"; chmod +x "$RK_BIN"
fail=0
WIN_DENY=none  # on Windows (hook.WINDOWS) py is Python
LATE=0  # more seconds for a time limit: programs start slowly there
[ -z "$X" ] || { WIN_DENY=deny; LATE=10; echo "on Windows: 1 row with py wants another verdict"; }
# One process answers the rows: starting jq, bash, Python and jq anew for each took 20 to
# 26 minutes on Windows. The process has the environment of this line, and per row
# CLAUDE_PROJECT_DIR: a row that changes another variable the guard reads, or the folder,
# goes the old way, through the chain.
PY="$(command -v python3)"
SRV=("$PY" -I "$PATIENT" "$TESTS/hooks/test-guard-server.py" "$SCRIPTS/rk.py")
if [ "${BASH_VERSINFO[0]}" -ge 4 ]; then # plain pipes: Windows' own Python reads no fifo
  coproc "${SRV[@]}"
  exec 8>&"${COPROC[1]}" 9<&"${COPROC[0]}"
else # macOS's bash 3.2 has no coproc
  mkfifo "$TOP/ask" "$TOP/answer" || exit 1
  "${SRV[@]}" < "$TOP/ask" > "$TOP/answer" &
  exec 8> "$TOP/ask" 9< "$TOP/answer"
fi
# a process that died or does not answer ends the suite, also from a subshell
trap 'exit 1' TERM
dead() { echo "FAIL the guard's process $1; rows are left unasked"; kill -TERM $$; exit 1; }
trap 'dead "is gone (broken pipe)"' PIPE
state() {
  ST="$PWD|$PATH|${LANG-}|${LC_ALL-}|${HOME-}|${TMPDIR-}|${XDG_CACHE_HOME-}|${CLAUDE_PLUGIN_ROOT-}"
  ST="$ST|${CLAUDE_PID-}|${CLAUDE_CODE_SESSION_ID-}|${RK_BIN-}|${RK_HOOK_BIN-}|${RK_HARNESS-}"
}
state; ST0="$ST"
# HOLDS: the rows of this file that the helpers ask; raise it with new rows
HOLDS=2811 BOTH="" CPU_MS=0
both() { local BOTH=1; "$@"; }
chain() { # chain <tool_name> <agent_id> <cwd> <command>: the hook's output, the old way
  # the command on jq's input, not as an argument: Linux allows 128 KB in one argument,
  # Windows about 32,000 characters
  printf '%s' "$4" | jq -Rs --arg n "$1" --arg a "$2" --arg d "$3" \
    '{tool_input:{command:.}} + (if $n == "" then {cwd:$d} else {tool_name:$n} end) + (if $a == "" then {} else {agent_id:$a} end)' |
    "$BASH" "$G"
}
ask() { # ask <tool_name> <agent_id> <cwd> <command>: sets GOT, the verdict, and WHY, its reason
  local out="" raw="" ms mark=c
  state
  if [ "$ST" = "$ST0" ]; then
    printf '%s\0' "$1" "$2" "$3" "${CLAUDE_PROJECT_DIR-}" "$BOTH" "$4" >&8
    { IFS= read -r -d '' -t 120 GOT && IFS= read -r -d '' -t 120 WHY &&
      IFS= read -r -d '' -t 120 ms && IFS= read -r -d '' -t 120 raw; } <&9 ||
      dead "died or gave no answer in 120 s at: ${4:0:60}"
    CPU_MS=$((CPU_MS + ms))
    if [ -z "$BOTH" ]; then echo i >> "$TOP/rows"; return 0; fi
    mark=b
  fi
  echo "$mark" >> "$TOP/rows"
  out="$(chain "$1" "$2" "$3" "$4")"
  if [ "$mark" = b ]; then
    [ "$out" = "$raw" ] || { echo "FAIL the chain says otherwise: ${4:0:200}: chain=$out process=$raw"; fail=1; }
    return 0
  fi
  GOT="" WHY=""
  # (a jq only where there is something to read: on Windows each start of a program counts)
  if [ -n "$out" ]; then
    out="$(printf '%s' "$out" | jq -r '.hookSpecificOutput | (.permissionDecision // "none"), (.permissionDecisionReason // empty)')"
    GOT="${out%%$'\n'*}"
    case "$out" in *$'\n'*) WHY="${out#*$'\n'}";; esac
  fi
  GOT="${GOT:-none}"
}
# T-781: an ask about more than one line or 500 characters is refused, with words of its own.
# A row that wants ask gets ask for that refusal, but only where the line is that long: an
# ask about a long line and such a refusal of a short one both fail the row
sized() { # sized <command>: changes GOT
  local long=""
  case "$1" in *$'\n'*) long=1;; esac
  [ "${#1}" -le 500 ] || long=1
  case "$GOT:$WHY" in
    "deny:"*"rk does not ask the user about a call this long"*) GOT="${long:+ask}"; GOT="${GOT:-refused-though-short}";;
    "ask:"*) [ -z "$long" ] || GOT=asked-though-long;;
  esac
}
t() {
  local got why
  # cwd: the session's folder (T_CWD, else the scratch repo); M reads it for git and cp
  ask "" "${3:-}" "${T_CWD:-$CLAUDE_PROJECT_DIR}" "$2"
  sized "$2"
  got="$GOT" why="$WHY"
  # D-309 guard: no teammate line in this file gets allow, whatever the row wants
  [ -n "${3:-}" ] && [ "$got" = allow ] && { echo "FAIL teammate line got allow: $2"; fail=1; }
  # a ta none row says the delete, ledger and waste rules have no opinion (R13): there the
  # teammate rule (M) may still deny with its own text; tm rows pin M exactly, a tm deny row
  # its text too (F8); a no-allow row takes none or deny
  if [ "$1" = none ] && [ -n "${3:-}" ] && [ -z "${4:-}" ] && [ "$got" != none ]; then
    case "$got:$why" in "deny:Hand it to the lead: "*) got=none;; esac
  fi
  [ "$1" = no-allow ] && case "$got" in none|deny) got=no-allow;; esac
  if [ -n "${4:-}" ] && [ "$got" = deny ]; then
    case "$why" in "Hand it to the lead: "*) ;; *) got="deny-by-another-rule";; esac
  fi
  [ "$got" = "$1" ] || { echo "FAIL want=$1 got=$got agent=${3:-}: $2"; fail=1; }
}
ta() { t "$1" "$2" a1b2c3; }
# Timing (DB-86, D-131, crit8 B2): a hook past its timeout gives no decision, the command
# runs. hooks.json sets none, so Claude Code's default holds: 600 s for a command hook. The
# timed cases took seconds to minutes before their fixes. Judged by the CPU time the guard's
# process takes for the requests (with the programs the hook starts): at most ~1 s each with
# /usr/bin/python3 3.9 (T-584). 16 busy loops on 12 cores raised CPU time by a tenth but wall
# time by half (DB-217); on the Apple efficiency cores (taskpolicy -b) it grows about 4.8x,
# so the limits of 8 s (16 s for backtracking) hold there too. The times named at the rows
# below were taken through the whole chain. The wall cap (10x the limit, under the 600 s
# hook timeout) still catches a stall that spends no CPU; one request is cut at 120 s anyway.
within() { # within <CPU s> <label> <command...>: FAIL over that CPU time or 10x in wall time
  local CPU_MS=0 s0=$SECONDS
  case "$1" in ''|*[!0-9]*) echo "FAIL timing unread (limit '${1:0:20}'): ${2:0:60}"; fail=1; return 0;; esac
  "${@:3}"
  if [ "$CPU_MS" -gt $(($1 * 1000)) ] || [ $((SECONDS - s0)) -gt $((10 * $1)) ]; then
    echo "FAIL took $CPU_MS ms CPU, $((SECONDS - s0)) s wall (limit $1 s CPU): ${2:0:60}"; fail=1
  fi
  return 0
}
(fail=0; within 8x selfcheck true >/dev/null; [ "$fail" = 1 ]) || { echo "FAIL within accepts a bad limit"; fail=1; }
# deny
t deny 'git --no-pager clean -fd'; t deny 'git -c core.x=1 rm f'; t deny 'git -C d clean -fdx'; t deny 'git status; git clean -f'
both t deny 'rm -rf x'; t deny 'cd a && rm f'; t deny "find . -name '*.pyc' -delete"
both t deny "python3 -c \"import shutil; shutil.rmtree('x')\""; t deny 'git rm f'; t deny 'ls | xargs rm'
t deny 'xargs -0 rm'; t deny 'sudo rm -rf /x'; t deny 'FOO=1 rm f'; t deny '/bin/rm f'; t deny 'rmdir d'
t deny 'unlink f'; t deny 'find . -exec rm {} \;'; t deny 'for f in *; do rm $f; done'
t deny 'git -C d rm f'; t deny 'ls; (rm f)'; t deny 'echo $(rm f)'; t deny 'git clean -fdx'
t deny 'timeout 5 rm x'; t deny 'nice rm x'  # git worktree remove w: ask since A2 (DB-22), below
t deny "bash -c 'rm -rf x'"; t deny 'sh -c "rm -rf x"'; t deny 'eval rm x'
t deny '/opt/py/bin/python -c "import shutil; shutil.rmtree(1)"'
t deny "$W sr1 \"t\" f && rm g"
# hunt finding 2: the arguments of a Python script or module are data (the AGENTS.md rk
# form); the code of -c still is, wherever the Python stands in the words
t none 'python3 -I /k/scripts/rk.py add debt "waste helper should replace shutil.rmtree in tests" --who exp4 --desc x'
ta none 'python3 -I /k/scripts/rk.py search rmtree'; t none 'python3 -m pytest -k "not os.remove"'
t none 'grep -n python3 notes.txt -e rmtree'; t none 'python3 -c "print(1)" os.unlink'
t deny 'python3 -W ignore -c "import shutil; shutil.rmtree(1)"'; t deny "python3 -Ic 'import os; os.unlink(\"f\")'"
t deny "python3 -c'import shutil; shutil.rmtree(1)'"; t deny 'docker exec c python3 -c "import shutil; shutil.rmtree(1)"'
t deny 'uv run python -X dev -c "import os; os.rmdir(\"d\")"'; t deny 'ls | xargs python3 -c "import os, sys; os.remove(sys.argv[1])"'
ta deny 'find . -name "*.tmp" -exec python3 -c "import os, sys; os.remove(sys.argv[1])" {} \;'
# crit1 F1: an option whose value is unknown never hides the -c code (0.2.10 denied these):
# known value options take their value, anything else falls back to every word
t deny "python3 --check-hash-based-pycs default -c \"import shutil; shutil.rmtree('pm')\""
t deny 'python3 --future-opt val -c "import os; os.remove(\"f\")"'; t deny 'python3 -Z val -c "import shutil; shutil.rmtree(1)"'
t deny 'python3 -X importtime -W error -c "import shutil; shutil.rmtree(1)"'; t deny 'python3 -Wdefault -Xdev -Ic "import os; os.unlink(1)"'
t deny 'python3 -V:3.11 -c "import shutil; shutil.rmtree(1)"'; t deny 'python3 --check-hash-based-pycs=always -c "import os; os.rmdir(1)"'
t none 'python3 -I -X utf8 rk.py search rmtree'; t none 'python3 --check-hash-based-pycs never rk.py search os.remove'
# a value that looks like an option, - and --: not read for certain, so every word (0.2.10)
t deny 'python3 -W -c "import shutil; shutil.rmtree(1)"'; t deny 'python3 -- -c "import os; os.remove(1)"'
t deny 'python3 - -c "import shutil; shutil.rmtree(1)"'; t deny 'python3 --check-hash-based-pycs -c "import os; os.unlink(1)"'
# none
t none 'git --no-pager log -S clean'; t none 'git log -S rm'; t none 'git -C d diff -G clean'; t none 'git grep clean'; t none 'git show HEAD:rm'; t none 'git blame -L 1,2 clean'
both t none 'echo confirm'; t none 'grep -rn rmdir .'; t none 'docker run --rm img'; t none 'ls -la'
t none 'git status'; t none "git commit -m 'rm stuff'"; t none 'echo rmate'; t none 'cat rm.txt'
t none "$W sr1 t f; ls"; t none "$W sr1 t f \$(whoami)"; t none "$W sr1 t f > o"
# no auto-allow any more: the helper gets the normal prompt (crit3 F2/F4/F7)
t none "bash $W sr1 \"t\" f"; t none "$W sr1 t f"; t none "sh $W sr1 t f"
t none "bash \"$W\" sr1 t f"; t none 'bash ${CLAUDE_PLUGIN_ROOT}/skills/waste/waste.sh sr1 t f'
t none "bash -c 'x' /x/skills/waste/waste.sh y"; t none 'bash /x/skills/waste/waste.sh sr1 t f'
t none "chmod -R 000 . $W y"; t none "echo $W y"; t none "bash -x $W sr1 t f"
t none "$W a b /r/*"; t none "$W a b ~/p/.env"
# DB-86 (was DB-5's false hit): heredocs are parsed; a body written by text-only commands
# (cat, tee, echo, git commit, ...) is data, so these six were deny and are none now
both t none $'cat > f.md <<\'EOF\'\nrm src/App.css\ngit clean -fd\nEOF'
t none $'cat > f.md <<EOF\nrm -rf dist\nEOF'
t none $'cat <<\'EOF\' | tee f.md\nrm a\nEOF'
t none $'cat >> f.md <<-EOF\n\trm a\n\tEOF'
t none $'tee f.md <<"EOF" >/dev/null\nfind . -delete\nEOF'
t none $'cat > f.md <<\\EOF\nrm a\nEOF\necho done'
t none $'cat > f.md <<\'EOF\'\n$(rm a)\nEOF'  # quoted word: no expansion (DB-86, was deny)
t deny $'cat > f.md <<EOF\n$(rm a)\nEOF'
t deny $'cat > f.md <<EOF\n`rm a`\nEOF'
both t deny $'cat > f <<\'EOF\'\nx\nEOF\nrm f'
t deny $'cat > f <<\'EOF\' ; rm f\nx\nEOF'
t deny $'cat <<\'EOF\' \\\n; rm f\nx\nEOF'
both t ask $'cat > f.md <<\'EOF\'\nx\nrm f'  # no end line: bash reads rm f as data; DB-86: cannot read -> ask (was deny)
t deny $'cat <<\'EOF\' > f && rm f\nx\nEOF'
t deny $'cat <<\'EOF\' | bash\nrm f\nEOF'
t deny $'cat <<\'EOF\' | tee f | sh -s\nrm f\nEOF'
t deny $'cat <<\'EOF\' | python3\nimport os; os.remove("f")\nEOF'
t deny $'bash <<\'EOF\'\nrm f\nEOF'
t deny $'sh <<EOF\nrm f\nEOF'
t deny $'zsh -s <<\'EOF\'\nrm f\nEOF'
t deny $'python3 - <<\'EOF\'\nimport shutil; shutil.rmtree("f")\nEOF'
t deny $'ssh h <<\'EOF\'\nrm f\nEOF'
t deny $'xargs sh <<\'EOF\'\nrm f\nEOF'
t deny $'eval "$(cat <<\'EOF\'\nrm f\nEOF\n)"'
t deny $'source <(cat <<\'EOF\'\nrm f\nEOF\n)'
t none $'cat <<A <<B\nrm f\nA\nB'  # both bodies data (DB-86, was deny)
# crit5 F1: write a script with a heredoc, then run it in the same command
for run in 'sh x.sh' 'bash x.sh' '. ./x.sh' 'source x.sh' 'chmod +x x.sh && ./x.sh' 'env sh x.sh' 'sh<x.sh' 'xargs -a x.sh sh -c' 'make' 'crontab x.sh'; do
  t deny $'cat > x.sh <<\'EOF\'\nrm f\nEOF\n'"$run"
  t deny $'tee x.sh <<\'EOF\' >/dev/null\nrm f\nEOF\n'"$run"
done
t deny $'cat > x.sh <<\'EOF\' ; sh x.sh\nrm f\nEOF'
t deny $'cat > x.sh <<\'EOF\' && sh x.sh\nrm f\nEOF'
t deny $'tee x.sh <<\'EOF\' | sh\nrm f\nEOF'
t deny $'tee >(sh) <<\'EOF\'\nrm f\nEOF'
t deny $'cat <<\'EOF\' > >(sh)\nrm f\nEOF'
t deny $'cat <<-\'EOF\' > x\n\trm f\n\tEOF\nsh x'
t deny $'cat <<"EOF" > x\nrm f\nEOF\nsh x'
t deny $'cat <<EOF > x\nrm f\nEOF\nsh x'
t deny $'cat <<A > x\nrm f\nA\ncat <<B\nhi\nB\nsh x'
t deny $'cat > Makefile <<\'EOF\'\nall:\n\trm f\nEOF\nmake'
t deny $'cat > x.py <<\'EOF\'\nimport shutil; shutil.rmtree("f")\nEOF\npython3 x.py'
t deny $'cat > .git/hooks/pre-commit <<\'EOF\'\nrm f\nEOF\nchmod +x .git/hooks/pre-commit; git commit -m x'
# crit5 F2: a << that is quoted or in a comment is not a heredoc; bash runs the following lines
t deny $'cat f "<<EOF"\nrm f\nEOF'
t deny $'cat f \'<<EOF\'\nrm -rf src\nEOF'
t deny $'cat f # <<EOF\nrm f\nEOF'
t deny $'echo "<<EOF"\nrm f\nEOF'
# crit5 F3: bash ends the body at the whole delimiter word, not at its first word characters
t deny $'cat > f <<E\\OF\nx\nEOF\nrm f\nE'
t deny $'cat > f <<"E"OF\nx\nEOF\nrm f\nE'
t deny $'cat > f <<\'E\'OF\nx\nEOF\nrm f\nE'
t deny $'cat <<\'EOF\' <<\'X\'\na\nEOF\nb\nX\nrm f'
t deny $'cat <<\'EOF\'\nhi\nEOF\nrm f'
t deny $'cat <<\'EOF\' ||\nx\nEOF\nrm f'
t none $'git commit -m "$(cat <<\'EOF\'\ncleanup\nrm stale files\nEOF\n)"'  # a commit message (DB-86, was deny)
# P9: a separator inside a quoted argument of a text/read command is not a command position
t none 'grep -E "a|b|unlink|rmtree" file'; t none 'grep -E "a\|b\|unlink" f';t none "grep -E 'x|unlink|y' f"; t none "grep -rnE 'rmtree|unlink|rm -rf' . | head -20"
t none 'echo "a; rm b"'; t none "git commit -m 'fix: x; rm stale y'"; t none 'git commit -m "a (rm b)"'
t none "git --no-pager log --format='%h|rm' -n 3"; t none 'grep -E "a|rm" f 2>&1 | head'; t none $'echo \'a\'"; rm f"'
t none "printf '%s\n' 'x && git clean -f' >&2"; t none "cd d && grep -c 'a;rm' f"
# P9 bypass probes: every one must still deny
t deny "echo 'a'; rm f"; t deny 'echo "a" && rm f'; t deny 'echo "a" || rm f'; t deny "grep 'a' f & rm f"
t deny 'echo "$(rm f)"'; t deny 'echo "`rm f`"'; t deny "echo \$'a\\'b'; rm f; echo 'x'"
t none 'echo "${x:-a; rm b}"'; t deny 'echo "${x:-$(rm b)}"'  # a default value is text (DB-86, was deny)
t deny "echo a\\'; rm f; echo \\'"; t deny 'echo "a\\"; rm f; echo ""'; t deny $'echo "x"\nrm f'; t deny $'echo x # it\'s\nrm f'
t deny "echo 'a; rm b' | sh"; t deny 'echo "a; rm b" | bash'; t deny "FOO=1 echo 'a'; rm f"; t deny "echo 'a' | xargs rm"
t deny "echo 'a'; command rm f"; t deny "echo 'a'; builtin rm f"; t deny "echo 'a'; /bin/rm f"; t deny "echo 'a'; \\rm f"
t deny "{ echo 'a'; rm f; }"; t deny '(echo "a"; rm f)'; t deny "git -c alias.x='!a; rm f' x"; t deny "ssh h 'cd x; rm f'"
t deny "docker exec c sh -c 'x; rm y'"; t deny 'git commit -m "a; rm b" && rm c'; t deny "echo 'a' >&2; rm f"
t deny "find . -name 'a;b' -delete"; t deny "git log --format='%h'; git clean -f"; t deny "git --no-pager log -S 'a; rm b' | sh"
t none "cat <<<'a; rm b'"; t deny "bash <<<'a; rm b'"; t deny "eval 'a; rm b'"; t deny "watch 'a; rm b'"; t deny "awk '{print}'; rm f"  # cat: DB-86, was deny
# the rules live in hook/ (D-131); the hooks never allow (D-309): no "allow" or 'allow'
# in its files, none in the launcher (DB-178: both quote styles)
HOOKPY=("$SCRIPTS"/hook/*.py "$SCRIPTS"/hook/guard/*.py)
[ "${#HOOKPY[@]}" -gt 5 ] || { echo "FAIL no hook files found: ${HOOKPY[*]}"; fail=1; }
[ "$(cat "${HOOKPY[@]}" | grep -cE "[\"']allow[\"']")" = 0 ] || { echo "FAIL a file of hook/ has an allow site"; fail=1; }
for f in "$HOOKS"/*.sh; do
  case "${f##*/}" in test-*) continue;; esac
  grep -qE "[\"']allow[\"']|permissionDecision.*allow" "$f" && { echo "FAIL wrapper ${f##*/} has an allow"; fail=1; }
done
reason="$(jq -n --arg c 'rm f' '{tool_input:{command:$c}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in "Deleting is off. Subagent/teammate: put one line per item at column 0 of your report: TO-WASTE: <path> -- <reason>; the lead moves it. Lead: run the research-kit waste helper (bash $WP <who> \"<reason>\" <path>); it asks the user. Temp/scratchpad files: leave them. If the delete word is only text (a report, a doc, a commit message) and the same command also runs something, split it, or write that file with the Write tool instead of a heredoc. Never rephrase the delete to get around this.") ;;
  *) echo "FAIL deny reason text: $reason"; fail=1;; esac
case "$reason" in *"write that file with the Write tool"*"TO-WASTE:"*|*"TO-WASTE:"*"write that file with the Write tool"*) ;; *) echo "FAIL deny hint missing: $reason"; fail=1;; esac
# tw: a subagent in a repo without a ledger, so the teammate rule (M) is off and a deny is the
# delete or waste rule's (DB-200: the waste-rule rows below were ta rows, which M's deny passed)
NL="$(mktemp -d)"; tw() { CLAUDE_PROJECT_DIR="$NL" ta "$@"; }
# subagent (agent_id set): waste helper denied, deletes denied, other commands untouched
both tw deny "bash $W sr1 t f"; tw deny "$W sr1 t f"; tw deny 'bash ${CLAUDE_PLUGIN_ROOT}/skills/waste/waste.sh a b c'
tw deny "bash -c 'bash /x/skills/waste/waste.sh a b c'"; tw deny 'cd /r && ./waste.sh a b c'
both ta deny 'rm -rf x'; ta none 'ls -la'; ta none 'bash test-waste.sh'; ta none 'git status'
# P9: naming the helper in a read command is not running it; running, sourcing or copying it is
both ta none 'sed -n 1,5p skills/waste/SKILL.md skills/waste/waste.sh'; ta none "grep -n reason $W | head"; ta none 'wc -l waste.sh'
ta none 'bash skills/waste/test-waste.sh'; ta none "git diff -- $W"
tw deny "\"$W\" a b c"; tw deny "echo x; $W a b c"; tw deny $'echo x\n'"$W a"; tw deny "( $W a )"; tw deny "command $W a"
tw deny "env FOO=1 $W a b c"; tw deny "source $W"; tw deny ". $W"; tw deny "cat $W | bash -s a b c"; tw deny "sed -n 1p $W | sh"
tw deny "xargs -a list $W"; tw deny "cp $W /tmp/w && /tmp/w a b c"; tw deny "chmod +x $W; ls"; tw deny "\$(echo $W) a b c"
tw deny "\`echo $W\` a b c"; tw deny "X=$W; \"\$X\" a b c"; tw deny "ln -s $W w"; tw deny "/bin/sh $W a"
# crit8 B1: shapes that run the helper without a known runner word; 0.2.0 denied them all
V=skills/waste/waste.sh
tw deny "find skills -name waste.sh -exec {} a b c \\;"; tw deny "find skills -name waste.sh -exec bash {} a b c \\;"
tw deny "awk 'BEGIN{system(\"bash $V a b c\")}'"; tw deny "git -c core.pager='sh $V a b c' log"; tw deny "watch -n1 $V a b c"
tw deny "caffeinate $V a b c"; tw deny "script -q /dev/null $V a b c"; tw deny "osascript -e 'do shell script \"bash $V a b c\"'"
tw deny "arch -arm64 $V a b c"; tw deny "ssh localhost $V a b c"; tw deny "if $V a b c; then :; fi"
tw deny "while $V a b c; do break; done"; tw deny "! $V a b c"; tw deny ">/dev/null $V a b c"
tw deny "case a in a) $V a b c;; esac"; tw deny "coproc $V a b c"; tw deny "parallel ::: $V"
# read commands that could still run or copy it
tw deny "sed -n 1p -e 'e bash $V' $V"; tw deny "sed -n '1w /tmp/x' $V"; tw deny "sed '1p' $V"; tw deny "cat $V > /tmp/x"
tw deny "cat $V >> /tmp/x"; tw deny "git show HEAD:$V --output=/tmp/x"; tw deny "git -c x=y log -- $V"; tw deny "grep x $V | sh"
tw deny "grep x $V & $V a"; tw deny "FOO=1 grep x $V"; tw deny "grep x $V \$(id)"
ta none "grep -n x $V 2>/dev/null"; ta none "sed -n '1,5p;9p' $V"; ta none "git -C d --no-pager log --oneline -- $V | head -3"
ta none "cd skills && grep -c x $V >&2"
# T-256 r1 probes (blind4 B2-B4, crit1 M1): a waste.sh run hidden from a raw-text read rule
# (quoted or escaped -exec / --pre, bash -n +n) stays refused for agents: the read rule judges
# the words with quotes and backslashes removed (DB-159); the lead gets the normal prompt
for c in "find pm/old -type f '-exec' bash $W lead r '{}' ';'" "find pm/old -type f -e\\xec bash $W lead r '{}' \\;" \
  "rg '--pre' $W x ." "rg '--pre' bash x $W" "rg \\--pre bash x $W" "bash -n +n $W lead r pm/x"; do
  t none "$c"; tw deny "$c"
done
# DB-159 (T-265): rg, find, diff, shellcheck, bash -n / sh -n read the helper when every option
# word is one known to run no program and write no file, and no word has an expansion left
ta none "rg -n x $V"; ta none "find skills -name waste.sh"; ta none "diff $V /tmp/x"; ta none "shellcheck $V"
ta none "bash -n $V"; ta none "cd skills && rg -c x $V | head -3"; ta none "sh -n $V 2>/dev/null"
ta none "rg -n -e 'a|b' -C3 '$V' >/dev/null"; ta none "find . -name waste.sh -type f -mtime -7 -print"
ta none "rg -n x -g '*.sh' $V"
ta none "diff -u $V /tmp/x | head"; ta none "shellcheck -x -S warning $V"; ta none "\"grep\" -n x $V"
tw deny 'rg $X '"$V"; tw deny "rg {--pre,bash} x $V"; tw deny "rg --pre=bash x $V"; tw deny "rg --hostname-bin x $V"
tw deny "rg x skills/*/waste.sh"; tw deny "rg \"\$X\" $V"; tw deny "/usr/bin/rg x $V"; tw deny "FOO=1 rg x $V"; tw deny "nice rg x $V"
for f in "-exec sh '{}' \\;" "-execdir sh '{}' +" "-ok sh '{}' \\;" "-okdir sh '{}' \\;" "-delete" "-fprint /tmp/x" "-fprint0 /tmp/x" \
  "-fprintf /tmp/x %p" "-fls /tmp/x"; do
  tw deny "find . -name waste.sh $f"
done
tw deny "bash -n -o posix $V a b c"; tw deny "bash -n +o posix $V"; tw deny "bash -n -c x $V"; tw deny "bash -nx $V"
tw deny "sh -n +n $V"; tw deny "bash -n --rcfile x $V"; tw deny "bash -n $V && bash $V a b c"; tw deny "diff $V <(cat x)"
tw deny "shellcheck -f diff $V | git apply"; tw deny "rg -n x $V 1>/tmp/x"; tw deny "rg -n x $V >> /dev/null"
for c in "rg -n x $V" "find skills -name waste.sh" "diff $V /tmp/y" "shellcheck $V" "bash -n $V"; do
  tw deny "$c | sh"; tw deny "$c > /tmp/x"
done
tw deny 'python3 -I rk.py add debt "waste.sh: rg reads it" --who x'
# T-985: the waste rule and the teammate rule read rg, diff, shellcheck and find with one list
tw none "diff --unified=3 --ignore-all-space $V /tmp/x"; tw none "shellcheck --severity=warning --shell=bash $V"
tw none "find . -name waste.sh -type f -newer x -print"
for c in "diff --side-by-side $V /tmp/x" "diff --suppress-common-lines $V /tmp/x" "shellcheck --norc $V" \
  "shellcheck --list-optional $V" 'find . -name waste.sh -perm 644' 'find . -name waste.sh -ls'; do
  tw none "$c"; tw deny "$c | sh"
done
# T-985: who names the helper to a command that only reads, or to an rk command that starts
# nothing, does not run it; a copy, a program and a shell stay refused
for c in "rk find 'waste.sh'" 'rk add debt "waste.sh: rg reads it" --who x' 'grep -n mv waste.sh | cut -c1-80' \
  'ls -l waste.sh; date' "stat $V && sort $V | uniq -c" "test -f $V" 'cut -c1-9 $X/waste.sh'; do
  tw none "$c"
done
for c in "rk task-brief T-1 --to a --append $V" "rk handoff $V" "rk \$X $V" "./rk find $V" "sort -o /tmp/x $V" \
  "stat $V | sh" "date; $V a b c" "echo $V | xargs bash" "bash < $V" "rk list > $V" "test -v $V" "printf -v x $V"; do
  tw deny "$c"
done
# DB-200: a $ before the closing ' of a single-quoted word is no $'..' (grep 'a$' was refused);
# an unquoted $'..' still fails the expansion check for any command but the plain readers
tw none "grep -n 'a\$' $V"; tw none "grep 'x\$' $V | head"; tw none "rg -n 'a\$' $V"; tw none "cat \$'a' $V"
tw deny $'rg $\'\\x2d-pre\' bash x skills/waste/waste.sh'; tw deny $'$\'bash\' skills/waste/waste.sh a b c'
tw deny $'cat skills/waste/waste.sh; $\'\\x62ash\' skills/waste/waste.sh a b c'
# DB-167: a line of plain readers only (cat, grep, head, ...: no option runs or writes) reads the
# helper through $name, ${name}, a glob or a { ...; } group; any other command keeps the
# expansion check, and the command word is never an expansion
ta none 'cat $CLAUDE_PLUGIN_ROOT/skills/waste/waste.sh'; ta none 'cat ${CLAUDE_PLUGIN_ROOT}/skills/waste/waste.sh'
ta none 'cat skills/waste/waste.sh*'; ta none 'head -n 5 skills/*/waste.sh'; ta none '{ cat skills/waste/waste.sh; }'
ta none 'grep -n reason "$HOME/skills/waste/waste.sh" | head'; ta none 'cd $HOME && wc -l skills/{waste,x}/waste.sh'
for c in '$X skills/waste/waste.sh a b c' 'c$X skills/waste/waste.sh a b c' '"$X" skills/waste/waste.sh' \
  '{ bash skills/waste/waste.sh a b c; }' 'cat skills/waste/waste.sh; $X a b c' 'cat ${X:-$(id)}/skills/waste/waste.sh' \
  'cat ${X:-a}/skills/waste/waste.sh' 'cat ${!X}/skills/waste/waste.sh' 'cat $X/skills/waste/waste.sh | sh' \
  'cat $X/skills/waste/waste.sh > /tmp/x' 'rg x $X/skills/waste/waste.sh' 'diff $X/skills/waste/waste.sh /tmp/x' \
  'ca? skills/waste/waste.sh a b c' 'cat skills/waste/waste.sh; ${X} a b c' '{ cat x; } && skills/waste/waste.sh a b c'; do
  tw deny "$c"
done
# crit5 B1 (T-294 r2): bash $[ ] arithmetic evaluates a value, and a subscript in it runs $( ):
# refused in reader-only lines too ($_ carries the value without a $( in the line)
tw deny 'cat /dev/null a\[\$\(bash\ /p/skills/waste/waste.sh\ me\ r\ x\)\]; cat /dev/null $[_]'
tw deny 'cat /p/skills/waste/waste.sh $[a[1]]'
tw none 'cat $CLAUDE_PLUGIN_ROOT/skills/waste/waste.sh'; tw none '{ cat skills/waste/waste.sh; }'
# DB-316 (T-645): the read rule judges the line of a plain sh -c '<line>' / bash -c, and the
# command after rk run --, as if it stood alone; the first row is the line that was refused
ta none "rk run -C /w -- sh -c 'cd src; grep -nE \"shipped\\(\\\"(waste.sh|preflight.py)\\\"\\)|bash \\{\" hook.py | head -20'"
for c in "sh -c 'grep -nE \"waste.sh\" hook.py'" "bash -c 'cat \$HOME/$V | head -3'" "rk run -- grep -n waste.sh hook.py" \
  "rk run -C /w -- rg -n waste.sh src" "sh -c \"sh -c 'grep -n x $V'\"" "cd src && sh -c 'wc -l $V' 2>/dev/null"; do
  tw none "$c"
done
for c in "sh -c '$V a b c'" "sh -c 'cat $V; bash $V a b c'" "sh -c \"sh -c 'bash $V a b c'\"" "rk run -- bash $V a b c" \
  "rk run -C /w -- sh -c 'cat x; $V a b c'" "rk run -- sh -c \"sh -c '$V a b c'\"" "rk run -C -- -- bash $V a b c" \
  "sh -c 'env X=1 $V a b c'" "sh -c 'eval bash $V a b c'" "sh -c 'echo $V | xargs bash'" "xargs -a list sh -c '$V'" \
  "X=$V; sh -c '\$X a b c'" "sh -c '\$0 a b c' $V" "sh -c '\"\$@\"' x $V a b c" "sh -c '\$(echo $V) a b c'" \
  "sh -c \"\\\`echo $V\\\` a b c\"" $'sh -c \'sh <<E\nbash skills/waste/waste.sh a b c\nE\'' $'sh -c \'cat x\nbash skills/waste/waste.sh a\'' \
  "sh -c 'cat $V' | sh" "sh -c 'cat $V | sh'" "cat $V | sh -c 'bash -s a b c'" "sh -c 'cat $V > /tmp/w'" "sh -c 'cat $V' > /tmp/w" \
  "sh -c 'rg --pre=bash x $V'" "rk run -- rg --pre=bash x $V" "sh -c 'rg \$X x $V'" "bash -lc 'bash $V a b c'" "/bin/sh -c '$V a b c'"; do
  tw deny "$c"
done
# in "..." the shell drops the \ of \$ and the inner shell expands it: $X may be --pre=bash
tw deny "sh -c \"rg \\\$X x $V\""; tw deny "sh -c \"sh -c 'rg \\\$X x $V'\""
# sh may be dash (Debian, Ubuntu): there &> is a & and a >, so a new command follows, and $'..' is no quote
tw deny "sh -c 'cat x &>/dev/null bash $V a b'"; tw deny "rk run -- sh -c 'grep -q x f &>/dev/null $V a b'"
tw deny "bash -c \"sh -c 'cat x &>/dev/null bash $V a b'\""; tw deny "sh -c \"grep \$'a\\\\'; bash $V a b #'\""
tw none "bash -c 'grep -q x $V &>/dev/null'"
# a character the reader uses for a quoted < (U+E03C) hides no option from it
tw deny $'sh -c \'rg x\xee\x80\xbc --pre=bash x skills/waste/waste.sh\''
# DB-165: rg reads the helper with the long options of the list; others are refused
ta none "rg --line-number --ignore-case -e x $V"; ta none "rg --fixed-strings --context 2 --glob '*.sh' x $V"
ta none "rg --count --word-regexp --type sh x $V"; ta none "rg --files-with-matches --regexp=x $V"
for o in --stats --json --pretty --sort=path --no-config --type-list --vimgrep --null; do
  tw none "rg $o x $V"; tw deny "rg $o --pre=bash x $V"
done
for o in --passthru --colors=x --search-zip; do tw deny "rg $o x $V"; done
tw none "rg --count --word-regexp --type sh x $V"
# D-265 (a): git takes a unique prefix of --output, also spelled with quotes or a backslash
ta deny "git log --outp=/tmp/x -p -- $V"; ta deny "git show HEAD:$V --outpu\\t=/tmp/x"; ta deny "git diff '--out'=/tmp/x $V"
# crit8 B2: blank_quoted is quadratic; a long line takes the old path at once (deny) instead of
# running past the hook timeout (a timeout gives no decision and the command runs)
long_lines() {
long="$(printf '%040000d' 0)"
t deny "rm f; echo \"$long\""; t deny "rm f; grep -E 'a|b' \"$long\""; ta deny "grep x $W; echo \"$long\""
t none "find . -name x; echo \"$long\""
near="$(printf '%01940d' 0)"; t none "echo \"x; rm f $near\""; t none "find . -name 'x;$near'"; ta none "grep '$near' $W"
}
within 8 'long lines' long_lines  # ~1.1 s CPU (python 3.9), 2.8 s on efficiency cores
# D-131: Python's re backtracks where grep did not; these took seconds to minutes before
# the patterns were made unambiguous (a timed-out hook gives no decision: the command runs)
backtracking() {
cc="$(printf -- '-C %.0s' $(seq 60))"
t deny "git ${cc}status; git clean -fd"; t none "git ${cc}status"
t none "env $(printf 'A=b %.0s' $(seq 10000))ls"
t none "$(printf '(xargs %.0s' $(seq 10000))"; t deny "$(printf '(xargs %.0s' $(seq 10000)) rm f"
t none "$(printf '(xargs %.0s' $(seq 1400))"
t none "$(printf '%040000d' 0 | tr 0 '\`')"
# crit1 B2: cubic/quadratic lines under the old 10000 limit, and many such lines in one
# command (the time added up per line): a line over 2000 or a command over 8000 characters
# is judged by delete words
t none "$(printf '(env find %.0s' $(seq 999))"; t none "$(printf '(xargs find %.0s' $(seq 830))"
sp="$(printf '%9990s' '')"; t none "env${sp}x"
t deny "$(for i in $(seq 20); do printf 'env%strue\n' "$sp"; done)"$'\nrm -rf x'
t deny "$(for i in $(seq 4); do printf '%s\n' "$(printf '(env find %.0s' $(seq 190))"; done)"$'\nrm -rf x'
}
within 16 'backtracking cases' backtracking  # ~2.4 s CPU (python 3.9), 6.5 s on efficiency cores
# crit1 B1: bash splits words only at blank, tab, newline; a Unicode blank (U+0085, U+00A0,
# U+2003, U+3000) or U+001C inside a word must not end it (Python's \s would)
for u in '\302\205' '\302\240' '\342\200\203' '\343\200\200' '\034'; do
  u="$(printf "$u")"
  both t deny "git -C a${u}b clean -fd"; t deny "A=b${u}c rm x"; t deny "env A=b${u}c rm x"
  LANG=en_US.UTF-8 t deny "git -C a${u}b clean -fd"
done
# crit8 m1: if/elif/while/until/coproc/! put a delete at command position too
t deny 'if rm f; then :; fi'; t deny 'while rm f; do :; done'; t deny 'until rm f; do :; done'; t deny '! rm f'
t deny 'if true; then :; elif rm f; then :; fi'; t deny 'coproc rm f'; t deny 'if ! rm f; then :; fi'
t none 'if grep -q rm f; then echo ok; fi'; t none 'while read -r l; do echo "$l"; done < f'
# D-131: the Windows launcher py counts as Python only on Windows and in PowerShell (tp
# below; Windows Bash in test_rk.py): a Bash command here is judged as before
t $WIN_DENY 'py -3 -c "import shutil; shutil.rmtree(1)"'
# D-131: the PowerShell tool (Windows): Remove-Item and its aliases, cmd /c del|rd, .NET
# Delete(); case-insensitive; no quote relaxation (PowerShell escapes with a backtick)
tp() {
  ask PowerShell "" "" "$2"
  sized "$2"
  [ "$GOT" = "$1" ] || { echo "FAIL want=$1 got=$GOT PowerShell: $2"; fail=1; }
}
for c in 'Remove-Item -Recurse -Force x' 'remove-item x' 'ri x' 'del x' 'erase x' 'rd /s /q x' 'rmdir x' \
  'rm -r x' 'Get-ChildItem *.tmp | Remove-Item' 'gci | % { Remove-Item $_ }' '& Remove-Item x' '. ri x' \
  'Microsoft.PowerShell.Management\Remove-Item x' 'echo a; Remove-Item x' 'if ($true) { del x }' \
  '$(Remove-Item x)' 'cmd /c del x' 'cmd.exe /c "rd /s /q x"' '[System.IO.File]::Delete("x")' \
  '(Get-Item x).Delete()' 'git clean -fdx' 'git rm f' 'echo "a\"; rm b' 'py -3 -c "import shutil; shutil.rmtree(1)"' \
  'powershell -Command "Remove-Item x"' 'pwsh -c "del x"' 'powershell "rm x"' 'iex "ri x"' \
  'Invoke-Expression "Remove-Item x"' 'pwsh -EncodedCommand AAAA' 'powershell.exe -enc AAAA' 'bash -c "rm x"' \
  '$null = Remove-Item x -Recurse' '$r = rm x' "Remove-Item('C:\\x')" 'cmd /s /c del x' 'cmd /q /c rd /s /q x' \
  'cmd /r del x' 'Get-ChildItem *.tmp | % Delete' 'gci | ForEach-Object -MemberName Delete' 'gci | foreach Delete' \
  'a, (rm x)'; do
  tp deny "$c"
done
for c in 'Get-ChildItem' 'git status' 'Get-Content rm.txt' 'echo "Remove-Item"' 'Select-String -Pattern del f' \
  'Write-Output "deleted 3 files"' 'Get-Item x | Format-List' 'git log -S rm' 'pwsh -File build.ps1' \
  'powershell -ExecutionPolicy Bypass -File x.ps1' 'iex "Get-Date"' 'py -3 -c "print(1)"' \
  '$x = Get-Item rm.txt' 'cmd /c dir' 'gci | % Name' 'Write-Output "% done, delete later"'; do
  tp none "$c"
done
# A1: PowerShell is parsed with its own quoting (backtick escape, '' in '...', here-strings)
for c in 'Write-Host "it'"'"'s"' "Write-Host 'it''s'" 'Write-Host "a`"b"' 'Copy-Item C:\a\b.txt C:\c\' \
  $'$s = @\'\nit\'s about rm x\n\'@' "Get-Content x # it's" "<# it's #> Get-Date"; do
  tp none "$c"
done
for c in $'$s = @"\n$(Remove-Item x)\n"@' $'Remove-Item `\n x' 'Write-Host "a`"b"; rm x'; do tp deny "$c"; done
both tp ask 'Write-Host "a`"; rm x'  # the string never closes: PowerShell runs nothing (was deny on raw text)
# crit1 m1: on Windows the PowerShell regexes see the lexed text, quoted separators hidden
for c in 'git commit -m "fix; rm wrapper"' 'git commit -m "notes (del key) fixed"' 'echo "a | del b"' "grep -n '; rm ' f.txt" \
  "Write-Output 'x; Remove-Item y'"; do
  tp none "$c"
done
# crit1 N2: a here-string body is text the PS rules see, as a '...' string (dev denied these)
for c in $'iex @\'\nRemove-Item x\n\'@' $'Invoke-Expression @"\nRemove-Item x\n"@' $'$c = @\'\nRemove-Item x\n\'@\niex $c'; do
  tp deny "$c"
done
tp none $'git commit -m @\'\nfix: drop the rm wrapper; it\'s done\n\'@'; tp none 'Get-ChildItem *.json | pwsh -File x.ps1'
tp none 'Write-Output "it'"'"'s done" | pwsh -File x.ps1'; tp deny $'& ([scriptblock]::Create(@\'\nRemove-Item x\n\'@))'
# DB-100 m5: [scriptblock]::Create runs its string like iex: a delete word in it denies, a
# script block without one passes
both tp deny "& ([scriptblock]::Create('Remove-Item x'))"; tp deny '[ScriptBlock]::Create("del x").Invoke()'
both tp none "& ([scriptblock]::Create('Get-ChildItem'))"; tp none '[scriptblock]::Create("Write-Output 3").Invoke()'
reason="$(jq -n '{tool_input:{command:"waste.sh a b c"},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in *"Lead:"*|"") echo "FAIL subagent reason text: $reason"; fail=1;; esac
# crit1 m1: the waste.sh read-only exception reads bash quoting; PowerShell closes "a\" there
tpa() {
  ask PowerShell a1 "" "$2"
  [ "$GOT" = "$1" ] || { echo "FAIL want=$1 got=$GOT PowerShell subagent: $2"; fail=1; }
}
both tpa deny 'cat "a\"; bash C:/k/skills/waste/waste.sh me r x; echo \"b"'; tpa deny 'grep x C:/k/skills/waste/waste.sh'
ta none 'grep x C:/k/skills/waste/waste.sh'; tpa deny 'rg -n x C:/k/skills/waste/waste.sh'  # DB-159: no PowerShell exception
# A1 (DB-86): the command is parsed; only command words decide
t none 'git commit -m "remove the rm wrapper"'; t none 'echo ";"; echo rm'; t none "printf '%s\n' rm unlink rmdir"
t none $'git commit -F - <<\'EOF\'\nrm the wrapper; git clean it up\nEOF'; t none 'git log --grep="rm -rf"'
t deny 'echo a\ #; rm f'; t deny 'X=1 env -u Y sudo -u root nice -n 5 rm f'; t deny 'command -p rm f'; t none 'command -v rm'
t deny '2>/dev/null rm f'; t deny 'RM -rf x'; t deny 'f() { rm x; }'; t deny 'echo x | xargs -I{} rm {}'
t deny 'find . -name x -exec sh -c "rm -f \"\$1\"" _ {} \;'; t deny 'find . -execdir git rm {} +'
t none 'find . -name rm -print'; t none 'find . -exec grep -l rm {} +'
t deny "git -c core.pager='rm f' log"; t deny 'kubectl exec p -- bash -lc "rm -rf /tmp/x"'
t deny 'echo "rm f" | sh'; t deny 'printf "%s" rm | bash -s'; t none 'echo rm | cat'; t deny "echo 'import shutil; shutil.rmtree(1)' | python3"
t deny 'sh -c "sh -c \"rm f\""'; t deny $'bash -c \'cat > x <<EOF\nrm f\nEOF\nsh x\''
t deny $'cat <<EOF | sh\n`rm f`\nEOF'; t none $'cat > f.md <<\'EOF\'\nuse `rm` with care; eval it\nEOF'
t none $'python3 - <<\'EOF\'\n\'\'\'it\'s a docstring\'\'\'\nprint(1)\nEOF'  # Python body need not read as shell
t none $'gh pr create --title t --body "$(cat <<\'EOF\'\n## Summary\n- don\'t keep it\nrm is guarded; git clean too\nEOF\n)"'
t none $'cat <<\'EOF\' | gh issue create --body-file -\nrm a; it\'s\nEOF'; t none $'grep -c sh <<<\'rm f\''
t deny $'docker exec -i c sh <<\'EOF\'\nrm f\nEOF'; t deny $'gh pr create --body "$(cat <<\'EOF\'\nx\nEOF\n)"; rm f'
t ask "echo 'unclosed"; ta deny "echo 'unclosed"; t ask 'echo $(ls'; t ask "$(printf '$(%.0s' $(seq 60))"
t ask $'cat > f <<EOF\nno end line'; t ask 'cat <<'
t none 'echo $((1<<2)) "$(( (3) ))"'; t deny 'echo $((rm f) )'  # bash reads the second as $( (rm f) )
# wrapper options the table lacks must not hide the command (the old "wrapper, anything, rm")
t deny 'sudo --user root rm f'; t deny 'timeout --signal KILL 5 rm x'; t deny 'xargs -J % rm %'; t deny 'sudo -t t rm f'
t deny 'sudo --weird v git clean -fd'; t ask 'sudo --weird v git branch -d b'; t none 'sudo apt install git'
t deny 'function f { rm x; }; f'; t deny 'coproc n { rm f; }'
# D-265 (b): after a wrapper option the table lacks, every later delete or runner word is read as
# a command word (its value may be one word, or more); the table still places it exactly (D-267)
for c in 'sudo --weird v xargs rm' 'sudo --weird v env rm x' 'sudo --weird v nice rm x' 'sudo --weird v ssh h rm x' \
  "sudo --weird v ssh h 'rm x'" "sudo --weird v eval 'rm x'" 'sudo --a x --b y rm f' 'sudo -E --weird v timeout 5 rm x' \
  'sudo --weird v env --odd w git clean -fd' 'sudo --weird v rimraf x' "nohup -x v perl -e 'unlink 1'" 'sudo -u root -g wheel rm f'; do
  t deny "$c"
done
for c in 'sudo --weird v echo hi' 'sudo --weird v grep -n x f' 'sudo -E make' 'xargs -0 grep -l x' 'sudo --weird v git log' \
  'sudo --weird=v ls'; do
  t none "$c"
done
t ask "sudo --weird v $(printf 'git %.0s' $(seq 21))"  # over 20 such words: not read (ask; agents denied)
# T-267 B2: the cap never ends the judging: the argv[1] reading and the rest of the line still decide
g21="$(printf 'git %.0s' $(seq 21))"
t deny "sudo --weird v $(printf 'rm %.0s' $(seq 21))"; t deny "sudo --weird v $g21; rm -rf x"; t deny "sudo --weird v $g21 && rm -rf x"
t deny "sudo --weird v $g21 && git clean -fdx"; t deny "sudo --weird v $g21 | xargs rm"; t ask "sudo --weird v $g21; git branch -d b"
# T-267 m1: a wrapper flag its manual lists without a value keeps the command word certain; a flag
# in neither table stays unsure (every later delete or runner word is read as a command word)
for c in 'xargs -0 grep -w rm f' 'sudo -E grep -rn rm .' 'ls | xargs -0 grep -l unlink' 'sudo -E find . -name rm' \
  'xargs -I{} grep -n rm {}' 'git ls-files -z | xargs -0 grep -l rm' 'xargs -0 grep -n unlink' 'sudo -E grep -rn rmdir /etc' \
  'sudo -n grep -r rm /etc/x' 'xargs -0r grep -l rm' 'sudo -Eu root grep -n rm f'; do
  t none "$c"
done
t deny 'sudo -Z v grep rm f'; t deny 'xargs -Q x grep rm f'; t deny 'sudo -Eu root rm f'; t deny 'sudo -E -Z v rm f'
t deny 'script -qF out rm -rf x'; t deny 'script -F out rm -rf x'  # macOS script -F is a flag (crit1 v2 N1)
# crit1 B3: options between -c / eval / watch and the command
t deny "bash -c -- 'rm -rf x'"; t deny "sh -c -- 'rm x'"; t deny "bash -c -x 'rm -rf x'"; t deny "bash -c -o errexit 'rm -rf x'"
t deny 'eval -- rm -rf x'; t deny 'watch -n 5 rm x'; t deny "watch -n 5 'rm x'"; t none "bash -c -x 'ls' rm"
# crit1 m2-m4, blind1 F6
t deny 'echo git clean -fdx | sh'; t deny 'echo find . -delete | sh'; t deny "git -c alias.x='clean -fdx' x"
t none $'git -c user.name="it\'s me" commit -m x'; t none "git -c user.name='a; rm' commit -m x"
t deny "git -c difftool.x.cmd='rm -rf y' difftool -y --tool x HEAD"; t deny "git -c remote.origin.uploadpack='rm -rf y;' fetch origin"
t deny "git -c core.fsmonitor='rm -rf y' status"; t none 'git -c core.fsmonitor=true status'  # crit1 n2
t deny 'setsid rm x'; t deny 'flock /tmp/l rm x'; t deny 'caffeinate rm x'; t deny 'script -q /dev/null rm x'
t deny 'parallel rm ::: a b'; t none '[ -f x ] && echo y'
t none 'timeout 60 grep -rn rm .'; t none 'xargs grep -l rm < files'; t none 'sudo grep -r rm /etc/x'
t none 'nohup python3 app.py --mode rm'
# crit1 N1: a pattern as the command word no longer asks (it misfired on globs fed to python,
# case patterns, heredoc bodies); {rm,-rf,x} and /bin/r[m] pass, as on dev (a ceiling)
for c in 'cat *.json | python3 -m json.tool' 'ls *.csv | python3 parse.py' "find . -name '*.md' | python3 count.py" \
  "git diff -- '*.py' | python3 x.py" "jq '.[]' f.json | python3 x.py" "curl -s 'https://x.org/a?b=[1]' | python3 -c 'import sys'" \
  'grep -l foo src/*.py | xargs -n1 python3 lint.py' $'python3 - <<\'EOF\'\n[print(x) for x in range(3)]\nEOF' \
  $'cat <<\'EOF\' | python3\nd["k"] = 1\nEOF' $'cat > x.py <<\'EOF\'\nimport sys\nprint(sys.argv[1])\nEOF\npython3 x.py' \
  'case $x in a) echo 1;; *) echo 2;; esac'; do
  t none "$c"; ta none "$c"; t deny "$c" a1b2c3 exact  # crit2 m3: M's deny pinned too
done
t deny 'echo rm f | python3'
# DB-100 m1: a quoted command word is read with its quotes removed (no ceiling); the
# ceiling is an expansion at the command word
t deny '"rm" x'; t deny "'rm' -rf x"; t deny 'r"m" x'; t deny '"/bin/rm" x'
# a judged body that does not read is judged line by line: a readable delete line denies, an
# unreadable line asks (crit1 B2: bash runs line 1 here before its syntax error). D-545: when its
# only fault is a quote left open to its end, bash runs every command before that quote and none
# after it, so the body is judged with that quote closed, and no line asks for not reading
t none $'cat > notes.md <<\'EOF\'\nit\'s done\nEOF\nnpm test'; t deny $'cat > x.sh <<\'EOF\'\nit\'s\nrm f\nEOF\nsh x.sh'
t deny $'bash <<\'EOF\'\nrm -rf x \'a\nb\'\necho \'open\nEOF'; t deny $'cat <<\'EOF\' | sh\nrm -rf x \'a\nb\'\necho \'open\nEOF'
ta deny $'bash <<\'EOF\'\nrm -rf x \'a\nb\'\necho \'open\nEOF'
t ask $'bash <<\'EOF\'\nrm -rf x \'a\nb\'\necho $(open\nEOF'; ta deny $'bash <<\'EOF\'\nrm -rf x \'a\nb\'\necho $(open\nEOF'
# T-256 r1 probes (blind4 B1, crit1 B1): a line that closes a quote opened on the line before
# runs its delete before bash hits the syntax error, also when the delete word is spelled so a
# raw-text check misses it (finding 4: DB-158). Read with the last quote closed (D-545), the
# delete denies and the branch delete asks the lead; agents are denied
for c in $'bash <<\'EOF\'\necho "a\n"; rm -rf x; echo "\n"\necho \'\nEOF' \
  $'bash <<\'EOF\'\nx="a\n"; \'r\'m -rf y\necho \'open\nEOF' $'bash <<\'EOF\'\nx="a\n"; r\\m -rf y\necho \'open\nEOF' \
  $'bash <<\'EOF\'\nx="a\n"; git branch -D old\necho \'open\nEOF'; do
  t deny "$c"; ta deny "$c"
done
t ask $'bash <<\'EOF\'\nx="a\n"; git branch --delete old\necho \'open\nEOF'
ta deny $'bash <<\'EOF\'\nx="a\n"; git branch --delete old\necho \'open\nEOF'
# D-545 (T-419): a heredoc body that writes a file and may be run later (crit5 F1) is prose more
# often than not. The recorded lead lines that asked "cannot read" (25 since 0.3.1, paths and
# names made neutral) and one probe per context pass: a pipe or a double-quoted word after it, a
# for loop, a function, an open double quote
while IFS= read -r j; do
  t none "$(jq -r .cmd <<<"$j")"
done < "$TESTS/hooks/test-guard-heredoc.jsonl"
[ "$(wc -l < "$TESTS/hooks/test-guard-heredoc.jsonl")" -ge 25 ] || { echo "FAIL D-545 fixture rows missing"; fail=1; }
for c in $'cat >> /tmp/x <<\'EOF\'\nit\'s\nEOF\ntail -2 /tmp/x | cut -c1-80' \
  $'cat >> /tmp/x <<\'EOF\'\nit\'s\nEOF\nrk staged T-1 --note "a b"' $'for f in a b; do cat >> /tmp/$f <<EOF\nteammate\'s\nEOF\ndone' \
  $'app() { cat >> "$1" <<EOF\nteammate\'s $2\nEOF\n}; app /tmp/x y' $'cat >> /tmp/x <<\'EOF\'\nsay "hi\nEOF\ntail -1 /tmp/x | cut -c1-9'; do
  t none "$c"; ta none "$c"
done
# what the body runs before the open quote is still judged; another fault still asks
for c in $'cat > x.sh <<\'EOF\'\nrm -rf y\nit\'s\nEOF\nmake' $'cat > x.sh <<\'EOF\'\nx=\'a\nb\'; rm -rf y\nit\'s\nEOF\nmake' \
  $'for f in a; do cat > x.sh <<EOF\nrm -rf $f\nit\'s\nEOF\ndone; sh x.sh'; do
  t deny "$c"; ta deny "$c"
done
t ask $'cat > x.sh <<\'EOF\'\ngit reset --hard\nit\'s\nEOF\nmake'
for c in $'cat >> /tmp/x <<\'EOF\'\nuse `rk\nEOF\n' $'cat >> /tmp/x <<\'EOF\'\nsee $(open\nEOF\n'; do
  t ask "${c}make"; ta deny "${c}make"; t none "${c}tail -1 /tmp/x | cut -c1-9"  # DB-291: only readers
done
# DB-291: a heredoc's text that only names a command is no command, when no command of the line
# can run it: Python code that cannot start a program or delete, text written to a file, and
# readers. hp <text> [line after the body] [head]: Python writes <text> to a file
HPY="python3 -I - <<'EOF'"
hp() { printf '%s\nfrom pathlib import Path\nPath("n.md").write_text("""x"\n%s\n"y""")\nEOF\n%s' "${3:-$HPY}" "$1" "${2:-}"; }
TR='rk teardown T-1 --run'
for x in "$TR" "run \`$TR\` now" 'rm -rf build' 'shutil.rmtree(x)' 'git worktree remove w'; do
  t none "$(hp "$x")"; t none "$(hp "$x" 'grep -n x n.md; date +%H:%M; sed -n 8,75p n.md | cut -c1-140; uptime')"
  t none "$(hp "$x" '' "cd /r && python3 -I - <<'EOF'")"; t none "$(hp "$x" '' "python3 -I <<'EOF'")"
  t none $'cat > n.md <<\'EOF\'\n'"$x"$'\nEOF\nsed -n 1,9p n.md | cut -c1-80; date'
  t none $'cat > n.md <<\'EOF\'\n'"$x"$'\nEOF\n'"$(hp "$x")"
done
t none $'python3 -I - <<\'EOF\'\n# os.remove(x)\nprint(1)\nEOF'
# ... it stays judged when a command of the line may run the file, or the shell changes the code
for a in 'sh n.md' 'make' './n.md' '. n.md' 'python3 n.md' 'git commit -m x' 'PATH=.:$PATH; tail n.md' \
  'date() { sh n.md; }; date' "alias date='sh n.md'; date" 'cut -c1-9 n.md | sh' "sed '1e sh n.md' n.md" \
  'sort --compress-program=./n.md x' './date' 'date $(sh n.md)'; do
  t deny "$(hp 'rm f' "$a")"; t ask "$(hp "$TR" "$a")"
done
t deny "$(hp 'rm f' 'rm n.md')"; t ask "$(hp x "$TR")"
for h in "python3 - <<'EOF'" "python3 -I -i - <<'EOF'" "sudo python3 -I - <<'EOF'" "python3 -I x.py <<'EOF'" \
  "docker exec -i c python3 -I - <<'EOF'" "python3 -I - <<'EOF' < n.py" "python3 -I - <<'EOF' <> n.py" \
  "python3 -I - <<'EOF' <&3" 'python3 -I - <<EOF' "python3 -I - <<'EOF' | sh" "python3 -I - > >(sh) <<'EOF'"; do
  t deny "$(hp 'rm f' '' "$h")"; t ask "$(hp "$TR" '' "$h")"
done
# ... and when the code could reach a program or a delete (each names one in its text too)
for p in 'import os' 'import shutil as s' 'from pathlib import os' 'import pathlib; pathlib.os' 'import runpy' \
  'getattr(Path("f"), "un" + "link")()' 'vars(Path)' 'Path.__dict__' '__builtins__' 'exec("x")' 'e = eval' \
  'import sys; sys.modules' $'match Path("f"):\n case Path(unlink=u): u()' 'from json import *' 'x ='; do
  t deny "$(hp $'rm f\n"y""")\n'"$p"$'\nprint("""x"')"; t ask "$(hp "$TR"$'\n"y""")\n'"$p"$'\nprint("""x"')"
done
t deny "$(hp "$TR"$'\n"y""")\nPath("d").rmdir()\nprint("""x"')"   # a delete by itself (T-650)
# ... and when Python can get other code than its heredoc: piped in (zsh feeds the pipe and the
# heredoc to it), the heredoc on another descriptor, another descriptor put on its input
RMA=$'\nimport os\nos.remove(\'f\')\nA\n'
for a in "cat <<'A' | python3 -I - <<'B'" "cat <<'A' |& python3 -I - <<'B'" "tee n.py <<'A' | python3 -I - <<'B'" \
  "grep . <<'A' | python3 -I - <<'B'" "cat <<'A' | python3 -I - 3<<'B'" "cat <<'A' | python3 -I - 3>&0 <<'B' 0>&3"; do
  t deny "$a$RMA"$'print(1)\nB'
done
for h in "python3 -I - 3<<'EOF'" "(cd .; python3 -I - 3<<'EOF')" "python3 -I - <<'EOF' 0>&3" "python3 -I - <<'EOF' 0<>n.py" \
  "cat n.py | python3 -I - <<'EOF'"; do
  t deny "$(hp 'rm f' '' "$h")"
done
t deny "$(hp 'rm f' $'print(1)\nB' "python3 -I - <<'EOF' <<'B'")"
t none "$(hp 'rm f' '' "python3 -I - 0<<'EOF' 2>&1")"
# ... and when an encoding line makes Python read the text differently
for c in $'# coding: unicode_escape\n' $'#!x\n# -*- coding=utf-7 -*-\n'; do
  t deny $'python3 -I - <<\'EOF\'\n'"$c"$'# \\x0aimport os; os.remove(\'f\')\nEOF'
done
t none $'python3 -I - <<\'EOF\'\nfrom pathlib import Path\nt = Path("a").read_text(encoding="utf-8")\nt += """x"\nrm f\n"y"""\nEOF'
# ... and when a number may be the script's name, not a descriptor (3 > out is not 3>out)
for h in "python3 -I 3 > out <<'B'" "python3 -I '3' >out <<'B'" "python3 -I 0 <<'B'" "python3 -I 0 2>&1 <<'B'" \
  "python3 -I 3 >out - <<'B'"; do
  t deny $'cat > 3 <<\'A\''"$RMA$h"$'\nprint(1)\nB'
done
for h in "$HPY 2>&1" "python3 -I - 2>/dev/null <<'EOF'"; do t none "$(hp 'rm f' '' "$h")"; done
# a note, then rk ledger commands, the lead's everyday line: rk runs nothing the line wrote
# note <text> <next command> [file]
note() { printf 'cat > %s <<'\''EOF'\''\n%s\nEOF\n%s' "${3:-n.md}" "$1" "$2"; }
for x in 'rm -rf build was stopped by the guard' "$TR" 'git reset --hard was refused' 'use `rk'; do
  for a in 'rk list' 'rk add debt x --desc d' 'rk close T-1 --note n --desc d' 'rk doctor 2>/dev/null | tail -1' \
    'pwd' 'test -f n.md' '[ -f n.md ] && stat n.md' 'sleep 1; which rk'; do t none "$(note "$x" "$a")"; done
done
t none "$(note 'rm f' 'rk add decision x --owner user --desc d && rk start T-1; rk recent -n 3')"
t none "$(hp 'rm f' 'rk set T-1 --note x')"
for a in 'rk list' 'rk search x | head -5' 'rk stage-result S-1 --file n.md'; do t none "$(note 'rm f' "$a" clean.sh)"; done
t deny "$(note 'rm f' 'rk list; rm n.md')"; t ask "$(note x "rk list; $TR")"
for a in 'rk run -- sh n.md' 'rk handoff snapshot' 'rk ui' 'rk teardown T-1' 'rk' 'RK_X=1 rk list' './rk list' 'uv run rk list' \
  'python3 - <<P'$'\nprint(1)\nP' 'sort n.md' 'diff n.md x' 'rg x n.md' "test -v 'a[\$(sh n.md)]'" "[ 'a[\`sh n.md\`]' -eq 0 ]"; do
  t deny "$(note 'rm f' "$a")"
done
# ... close, doctor, staged, land, trail and set --commit start git, and git runs what its config
# names: only after a line that writes nothing but .md files outside .git
for a in 'rk close T-1 --note n --desc d' 'rk doctor' 'rk staged T-1 --note n' 'rk land T-1 --note n' \
  'rk trail' 'rk trail --settle abc1=T-1' 'rk set T-1 --commit abc1' 'rk set T-1 --com=abc1'; do
  t none "$(note 'rm f' "$a")"; t deny "$(hp 'rm f' "$a")"
  for f in .git/config clean.sh .gitattributes '"$F"' .git/x.md; do t deny "$(note 'rm f' "$a" "$f")"; done
done
t deny $'cd .git && tee config <<\'EOF\'\nrm f\nEOF\nrk doctor'
# ... git and more rk commands beside them, after such a line too
for x in 'rm f' "$TR" 'git reset --hard was refused'; do
  for a in 'rk list; git status --short' 'git add n.md && git commit -m "a note" && rk close T-1 --note n --desc d' \
    'rk doctor; git log --oneline -3 | head -2; git diff --stat; git show --stat' 'rk pin D-1; rk reopen T-1 --note n' \
    'rk render; rk note add x --who p; rk task-brief T-1 --to jr1' 'rk guide team; rk story; rk trace D-1; rk brief'; do
    t none "$(note "$x" "$a")"
  done
done
for a in 'rk list; git status' 'rk pin D-1' 'rk note add x'; do t deny "$(note 'rm f' "$a" clean.sh)"; done
for a in 'git log -1 --format=%B --output=.git/config; rk doctor' 'git -c core.pager=x log; rk list' 'git clean -n; rk list' \
  'git diff {--output=.git/config,HEAD}; rk doctor' 'git checkout -b x; rk list'; do t deny "$(note 'rm f' "$a")"; done
# ... a line that writes over a program it calls: by its name, through a link, by a word the
# shell still changes, from Python
PD="$(mktemp -d)"; printf '#!/bin/sh\n' > "$PD/real-date$X"; chmod +x "$PD/real-date$X"; ln -s "real-date$X" "$PD/date$X"
( cd "$CLAUDE_PROJECT_DIR" && mkdir -p .git sub dots && : > .git/config &&
  { [ -z "$X" ] || { mkdir -p venv/bin && : > venv/bin/rk && : > dots/a.md; }; } && # Windows: no link to a missing file
  ln -s .git/config link.md && ln -s ../.git/config sub/link.md &&
  ln -s .git dir && ln -s venv/bin/rk lrk && ln -s dots/a.md good.md )
for f in venv/bin/rk rk ./RK lrk =rk 'venv/bin/r?' 'venv/bin/{rk,x.y}' '"$F"' '$PWD:s,x,venv/bin/rk,:s,zz,q.md' '~/bin/rk'; do
  t deny "$(note 'rm f' 'rk list' "$f")"; t ask "$(note "$TR" 'rk list' "$f")"
done
t deny "$(note 'rm f' date tools/date)"; t deny $'tee n.md tools/date <<\'EOF\'\nrm f\nEOF\ndate'
t deny "$(note 'rm f' "$(printf '%s\nprint(1)\nEOF' "$HPY")" venv/bin/python3)"
PATH="$(unixy "$PD"):$PATH" t deny "$(note 'rm f' date "$PD/real-date$X")"
for p in '"venv/bin/rk"' '"rk"' 'b"bin/rk"' 'f"{d}/rk"'; do
  t deny "$HPY"$'\nfrom pathlib import Path\nd = "x"\nPath('"$p"$').write_text("""x"\nrm f\n"y""")\nEOF\nrk list'
done
t none "$(note 'rm f' 'rk list' 'notes/rk.txt')"; t none "$(note 'rm f' 'rk list; date' '"$F.txt"')"
# ... a variable the line sets, or a word that the shell reads otherwise than it stands here
for a in 'printf -v PATH %s tools:$PATH; rk list' 'printf {-v,PATH} %s tools:$PATH; date' 'printf "$O" x; date' \
  "printf -v 'a[\$(sh n.md)]' x; date" ': ${F:=x}; date' ': ${F=x}; rk list' "echo 'a[x]'; test -v \"\$_\"" 'echo x; date $_' \
  'echo "${_@P}"; date' 'echo "${x:-$_}"; date' 'echo $((_)); date' 'echo $[_]; date' 'echo ${(e)x}; date' \
  "date \$'\\x2du'" $'echo $\\\n_; date' 'test {-v,x}' 'test -v "$x"' '[ "${PWD##*/}" -eq 0 ]' 'for x in a; do date; done' \
  'read x; date' 'export X=1; date' 'typeset x=1; date' 'mapfile x; date' 'X=1; date'; do
  t deny "$(note 'rm f' "$a")"; t ask "$(note "$TR" "$a")"
done
for a in 'test -f "$HOME/x"; date' "printf '%s\\n' \"\$HOME\"; rk list" 'echo "${HOME}" "${X:-a}"; date' "printf '\$_ \$((1))' >&2; date"; do
  case "$a" in *'$_'*) t deny "$(note 'rm f' "$a")";; *) t none "$(note 'rm f' "$a")";; esac
done
# ... printf: a first word with a blank cannot act as -v, but for -va[$(cmd)] and a file of such a name
for a in "printf -- '- done\\n'" "printf '- done\\n'" "printf '[ok] all\\n'" "printf '*** done ***\\n'" "printf '-- a b\\n'"; do
  t none "$(note 'rm f' "$a; date")"; t none "$(note "$TR" "$a; rk list")"
done
for a in "printf '-va[\$(sh n.md)]' x" "printf '-v x' y" 'printf -{v,w}"a b" x' 'printf -$O" b" x' 'printf -[v]*\ * x' 'printf {-v,"a b"} x' \
  'printf $O\ x y' "mkdir -- '-va[\$(sh n.md)]'; printf *\\ * x" "echo x > './-va[\`sh n.md\`]'; printf [-]v*\\ * x" 'printf * x'; do
  t deny "$(note 'rm f' "$a; date")"
done
t deny "$(hp 'rm f' 'printf *\ * x; date')"
t none "$(note $'rm f\n$_ ${x:=1} $((1)) $[1]' 'rk list; date')"
t deny $'cat > n.md <<EOF\nrm f\n$((_))\nEOF\ndate'
# ... rk set --commit behind a word the shell still changes
for a in '{--commit,abc1}' '$O abc1' '"${O:---commit}" abc1' '-{-commit=abc1,x}' "\$'\\x2d-commit' abc1" '?-commit* x'; do
  t deny "$(note 'rm f' "rk set T-1 $a" .git/config)"
done
t none "$(note 'rm f' 'rk set T-1 --note "costs {x}"')"
# ... a .md file counts by where it ends up: a link, a folder that is one, an unknown folder; and
# /dev/ holds more than devices
for a in 'rk doctor' 'rk close T-1 --note n --desc d' 'rk list; git status'; do
  for f in link.md dir/x.md sub/link.md './sub/../link.md' '$D/n.md' '~/n.md' '*.md' "/dev/..$CLAUDE_PROJECT_DIR/.git/config"; do
    t deny "$(note 'rm f' "$a" "$f")"
  done
  t deny $'tee n.md /dev/../x/.git/config <<\'EOF\'\nrm f\nEOF\n'"$a"
  t deny "$(printf 'cd sub && %s' "$(note 'rm f' "$a" link.md)")"; t deny "$(printf 'cd "$D" && %s' "$(note 'rm f' "$a")")"
  t none "$(note 'rm f' "$a" good.md)"; t none "$(printf 'cd sub && %s' "$(note 'rm f' "$a")")"
  t none "$(note 'rm f' "$a 2>/dev/null >&2" "$CLAUDE_PROJECT_DIR/sub/n.md")"
done
t deny $'cat > /dev/../x/n.sh <<\'EOF\'\nrm f\nEOF\nmake'; t none $'cat > /dev/stderr <<\'EOF\'\nrm f\nEOF\nmake'
# a program the code starts is judged as a command (it passed before)
for p in "os.system('X')" "os.popen('X')" "subprocess.run('X', shell=True)" "subprocess.check_output(['sh', '-c', 'X'])" \
  "s.Popen('X')" "system('X')"; do
  t ask $'python3 - <<\'EOF\'\n'"${p/X/$TR}"$'\nEOF'; t deny $'python3 - <<\'EOF\'\n'"${p/X/rm f}"$'\nEOF'
done
t deny $'python3 - <<\'EOF\'\nsubprocess.run(["rm", "-r", p], check=True)\nEOF'
t none $'python3 - <<\'EOF\'\nsubprocess.run(["git", "log", "-S", "rm f"], check=True)\nEOF'
# ... text that only fails to read as a command asks when it holds a delete word, else it passes
for p in "agent.run(\"it's done\")" "llm.call(\"don't do this\")" "db.call(\"SELECT 'a FROM b\")"; do
  t none $'python3 - <<\'EOF\'\n'"$p"$'\nEOF'
done
t ask $'python3 - <<\'EOF\'\nos.system("echo \'a; rm f")\nEOF'
# ... run and call are everyday names: a program only with a list, or where the code names subprocess
for p in "agent.run('rm the old plot and draw a new one')" "agent.run(\"it's done, rm later\")" "mock.call('rm f')"; do
  t none $'python3 - <<\'EOF\'\n'"$p"$'\nEOF'; t deny $'python3 - <<\'EOF\'\nimport subprocess as s\ns.run("rm f")\n'"$p"$'\nEOF'
done
t deny $'python3 - <<\'EOF\'\nrun(["rm", "f"])\nEOF'; t deny $'python3 - <<\'EOF\'\nx.call(("rm", "f"))\nEOF'
# A2 (DB-22): git guards these itself; the lead gets a prompt naming what goes and what stays
t ask 'git worktree remove w'; ta deny 'git worktree remove w'; t ask 'git -C r worktree remove ../w'
t deny 'git worktree remove --force w'; t deny 'git worktree remove -f w'; t deny 'git worktree prune'
both t ask 'git branch -d b'; t ask 'git branch --delete b c'; ta deny 'git branch -d b'
t deny 'git branch -D b'; t deny 'git branch -df b'; t deny 'git branch -d -f b'; t deny 'git branch --delete --force b'
t none 'git branch -m a b'; t none 'git worktree list'; t none 'git worktree add ../w -b x'
t deny 'git worktree remove w; rm f'
reason="$(jq -n '{tool_input:{command:"git worktree remove ../w"}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
[ "$reason" = "removes worktree ../w and the ignored files in it (git refuses if it has changed or untracked files); keeps files outside it." ] \
  || { echo "FAIL worktree ask reason: $reason"; fail=1; }
reason="$(jq -n '{tool_input:{command:"git branch -d b"},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in "deletes branch b "*"branches. A teammate"*"TO-WASTE:"*) ;; *) echo "FAIL subagent branch reason: $reason"; fail=1;; esac
# I2 / R8 (T-303, arch2-r1): a line that runs rk teardown with --run (also a prefix argparse takes,
# --ru) asks the lead, one prompt per run, and is denied for a teammate; the plan (no --run) gets
# no opinion; the raw git rows above (R9) stay as they are
for c in 'rk teardown T-1 --run' 'rk teardown --stage S-9 --base v0.3 --run' 'rk teardown --run --branch x' \
  'rk teardown T-1 --ru' '/opt/kit/bin/rk teardown T-1 --run' 'python3 -I /k/scripts/rk.py teardown T-1 --run' \
  "bash -c 'rk teardown T-1 --run'" 'cd /r && rk teardown T-1 --run' 'RK_X=1 rk teardown --run' './rk.py teardown --run' \
  'uv run rk teardown T-1 --run' 'uvx --from research-kit rk teardown --run' \
  'python3 -m research_kit.scripts.rk teardown --run' 'python -I -mresearch_kit.scripts.rk teardown --run' \
  'uv run python -m research_kit.scripts.rk teardown T-1 --run'; do
  t ask "$c"; ta deny "$c"
done
for c in 'rk teardown T-1' 'rk teardown --stage S-9 --base v0.3' 'python3 -I /k/scripts/rk.py teardown' \
  'uv run rk teardown T-1' 'python3 -m research_kit.scripts.rk teardown' 'uv run pytest teardown --run' \
  'rk land T-1 --note run' 'rk add task "teardown --run docs" --note n' 'rk teardown T-1 --r'; do
  t none "$c"
done
TD="removes the worktrees and branches that rk teardown lists as REMOVE (task finished, branch on the base, worktree clean) and the ignored files in them; run it without --run to see the list."
reason="$(jq -n '{tool_input:{command:"rk teardown T-1 --run"}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
[ "$reason" = "$TD" ] || { echo "FAIL teardown ask reason: $reason"; fail=1; }
reason="$(jq -n '{tool_input:{command:"rk teardown T-1 --run"},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
[ "$reason" = "$TD A teammate/subagent gets no prompt: denied. Hand the command to the lead as a plain line." ] \
  || { echo "FAIL subagent teardown reason: $reason"; fail=1; }
# DB-406: the move of a ledger has no way back: rk migrate asks the lead and is denied for a
# teammate; its help and --from, which only takes in lines, move nothing. These rows only judge
for c in 'rk migrate' 'rk migrate --repo /r' 'rk migrate --who jr1' '/opt/kit/bin/rk migrate' './rk.py migrate' \
  'python3 -I /k/scripts/rk.py migrate' '"/usr/bin/python3" "/k/scripts/rk.py" migrate' 'rk "migrate"' "rk mig'rate'" \
  "bash -c 'rk migrate'" 'cd /r && rk migrate' 'RK_X=1 rk migrate' 'rk list; rk migrate' 'rk migrate | tail -3' \
  'uv run rk migrate' 'uv run --with rk rk migrate' 'uvx --from research-kit rk migrate' 'env -C /r rk migrate' \
  'python3 -m research_kit.scripts.rk migrate' 'python -I -mresearch_kit.scripts.rk migrate' \
  'uv run python -m research_kit.scripts.rk migrate' 'rk run -- rk migrate' "rk run -C /r -- sh -c 'rk migrate'" \
  'echo x | xargs rk migrate' 'x=$(rk migrate)' 'for d in a b; do rk migrate --repo $d; done' '(cd /r; rk migrate) &' \
  'rk migrate # --help' 'rk migrate > --help' 'rk migrate; rk list --help' 'rk migrate; rk migrate --from b.jsonl' \
  "python3 -c \"import subprocess; subprocess.run(['rk', 'migrate'])\"" $'sh <<E\nrk migrate\nE'; do
  t ask "$c"; ta deny "$c"
done
for c in 'rk migrate --help' 'rk migrate -h' 'rk migrate --from pm/backups/b.jsonl' 'rk migrate --repo /r --from=b.jsonl' \
  'rk guide migrate-weeks' 'rk guide migrate' 'rk search migrate' 'rk search rk migrate' 'rk list' 'echo rk migrate' \
  'rk add task "rk migrate" --desc migrate --note n' 'grep -rn "rk migrate" guide' 'python3 manage.py migrate' \
  'git commit -m "T-1: rk migrate asks"' 'python3 -m alembic migrate'; do
  t none "$c"; ta none "$c"
done
t deny 'rk migrate; rm f'; t deny 'rk migrate; echo x > pm/ledger.jsonl'
MV="moves the project's ledger, unless it has moved already, to one file per week, and there is no way back; first every computer that uses the project must have rk 0.3.10 and the same state of the project."
ask "" "" "$CLAUDE_PROJECT_DIR" 'rk migrate'
[ "$GOT:$WHY" = "ask:$MV" ] || { echo "FAIL migrate ask reason: $WHY"; fail=1; }
ask "" x "$CLAUDE_PROJECT_DIR" 'rk migrate'
[ "$GOT:$WHY" = "deny:$MV A teammate/subagent gets no prompt: denied. Hand the command to the lead as a plain line." ] \
  || { echo "FAIL subagent migrate reason: $WHY"; fail=1; }
# DB-135 (D-264): deleters outside the first word list; git reset --hard and stash drop / clear
# lose work git keeps no copy of: the lead gets a prompt, a subagent hands the line over
for c in 'rimraf dist' 'npx rimraf dist' 'npx --yes rimraf@5 dist' 'pnpm dlx rimraf x' 'node_modules/.bin/rimraf x' \
  'srm -r x' 'rsync -a --delete src/ dst/' 'rsync -a --delete-after src/ dst/' 'rsync -a --del src/ dst/' \
  'rsync -a --remove-source-files a/ b/' "node -e \"require('fs').rmSync('x', {recursive: true})\"" \
  "node -e \"fs.unlinkSync('f')\"" "node --eval 'fs.rmdirSync(\"d\")'" "perl -e 'unlink \"f\"'" "perl -e 'unlink glob q(*.tmp)'" \
  'find . -name x -exec rimraf {} +' 'ls | xargs srm'; do
  t deny "$c"; ta deny "$c"
done
for c in 'rsync -a src/ dst/' 'rsync -a --delay-updates a/ b/' 'git reset --soft HEAD~1' 'git reset HEAD f' 'git stash list' \
  'git stash' 'git stash pop' 'node -e "console.log(1)"' 'node app.js' 'grep rimraf package.json' 'npm install rimraf' \
  "perl -ne 'print if /x/' f" 'cat srm.txt'; do
  t none "$c"
done
both t ask 'git reset --hard'; t ask 'git reset --hard HEAD~1'; t ask 'git -C r reset --ha'; t ask 'git stash drop'
t ask 'git stash drop stash@{1}'; t ask 'git stash clear'; ta deny 'git reset --hard'; ta deny 'git stash drop'; ta deny 'git stash clear'
reason="$(jq -n '{tool_input:{command:"git stash drop"}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
[ "$reason" = "drops stash@{0} for good; keeps the working tree and the other stashes." ] || { echo "FAIL stash drop reason: $reason"; fail=1; }
reason="$(jq -n '{tool_input:{command:"git reset --hard HEAD~1"}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in "drops the uncommitted changes to tracked files for good (resets to HEAD~1); keeps "*) ;; *) echo "FAIL reset reason: $reason"; fail=1;; esac
reason="$(jq -n '{tool_input:{command:"git stash clear"},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in "drops every stash for good"*"A teammate/subagent gets no prompt: denied. Hand the command to the lead"*) case "$reason" in *TO-WASTE*) echo "FAIL subagent stash reason names TO-WASTE: $reason"; fail=1;; esac;;
  *) echo "FAIL subagent stash reason: $reason"; fail=1;; esac
reason="$(jq -n '{tool_input:{command:"git stash drop; git branch -d b"},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in *"TO-WASTE:"*) ;; *) echo "FAIL subagent mixed ask lacks TO-WASTE: $reason"; fail=1;; esac
# DB-260 (0.3.5 W9): git checkout / restore / switch that overwrite uncommitted changes. $GR: a.txt
# and docs/d.txt changed, b.txt and docs/c.txt clean, branches topic and docs; $GC: the same, all clean
GR="$(mktemp -d)"; GC="$(mktemp -d)"; GT="$(mktemp -d)" # $GT: for paths whose place is taken
for d in "$GR" "$GC" "$GT"; do
  mkdir "$d/docs"; for f in a.txt b.txt docs/c.txt docs/d.txt f; do echo one > "$d/$f"; done
  { git -C "$d" init -q && git -C "$d" add . &&
    git -C "$d" -c user.name=pat -c user.email=pat@example.invalid commit -qm one &&
    git -C "$d" branch topic && git -C "$d" branch docs; } || { echo "FAIL git fixture $d"; fail=1; }
done
echo mine > "$GR/a.txt"; echo mine > "$GR/docs/d.txt"
for c in 'git checkout -- a.txt' 'git checkout a.txt' 'git checkout HEAD -- a.txt' 'git checkout HEAD a.txt' 'git checkout .' \
  "git checkout ':/'" "git checkout '*.txt'" 'git checkout -f topic' 'git checkout -qf' 'git checkout --forc topic' \
  'git checkout --pathspec-from-file=f' 'git checkout --pathspec-from-file f' 'git checkout docs/' 'git checkout b.txt a.txt' \
  'git restore a.txt' 'git restore -S -W a.txt' 'git restore -SW a.txt' 'git restore -s HEAD a.txt' 'git restore -- a.txt' \
  'git restore --pathspec-from-file=f' 'git switch --discard-changes topic' 'git switch -f topic' 'git switch --force topic' \
  'cd docs && git checkout -- ../a.txt' 'cd docs && git checkout -f' 'cd docs && git checkout HEAD d.txt' \
  "bash -c 'git checkout -- a.txt'" "bash -c 'git checkout HEAD a.txt'" 'x=$(cd docs && pwd); git checkout a.txt' 'sudo git checkout a.txt' \
  'git checkout -- $f' 'git checkout -- "$(git diff --name-only)"' 'git checkout -- {a,b}.txt' \
  'git diff --name-only | xargs git checkout --' 'git diff --name-only | xargs git checkout' 'ls | xargs git restore' \
  'find . -name a.txt -exec git checkout -- {} +' 'find . -name a.txt -exec git checkout {} \;' \
  'env -C docs git checkout -- b.txt' 'git -C "$R" checkout -- b.txt' 'GIT_WORK_TREE=/x git checkout -- b.txt' 'git --work-tree=/x checkout -- b.txt' \
  "git -c alias.co='checkout -- a.txt' co" 'git -C docs checkout d.txt' 'git -C docs -C .. checkout a.txt' \
  'git checkout --ours a.txt' 'git checkout --theirs -- a.txt' 'git restore --ours a.txt' 'git checkout -2 a.txt' 'git restore --theirs .'; do
  T_CWD="$GR" t ask "$c"
done
both t ask "git -C $GR checkout a.txt"; t ask "cd /x && git -C $GR checkout a.txt"
T_CWD="$(mktemp -d)" t ask 'git checkout -- a.txt' # no repo: git cannot tell
# crit1 1 and 2: a path from the text alone, also where the folder is unknown
for c in 'cd docs && git checkout .' 'cd docs && git checkout ..' 'cd docs && git checkout ../a.txt' "bash -c 'git checkout .'" \
  "bash -c 'git checkout ./a.txt'" "bash -c 'git checkout ../a.txt'" "bash -c 'git checkout docs/'" 'cd "$D" && git checkout .' \
  "bash -c 'git checkout .gitignore'" 'git checkout {a,b}.txt' 'git checkout ./{a,b}.txt' "bash -c 'git checkout {a,b}.txt'"; do
  T_CWD="$GR" t ask "$c"
done
t ask "cd $GR && git checkout $GR/a.txt"; t ask "bash -c 'git checkout $GR/a.txt'"
# a plain cd is followed: the rest of the line runs there
t ask "cd $GR && git checkout a.txt"; t ask "cd $GR; git checkout a.txt"; t none "cd $GR && git checkout -- b.txt"
t none "cd $GC && git checkout -- a.txt"
for c in 'cd docs && git checkout d.txt' 'cd docs; git checkout d.txt' $'cd docs\ngit checkout d.txt' 'ls && cd docs && git checkout d.txt' \
  'cd ./docs/ && git checkout d.txt' 'cd "docs" 2>/dev/null && git checkout d.txt' 'cd docs && cd .. && git checkout a.txt' \
  'cd docs || exit 1; git checkout d.txt' 'cd docs && ls | wc -l && git checkout d.txt' 'cd docs && git checkout d.txt || true'; do
  T_CWD="$GR" t ask "$c"
done
# a cd that moves nothing, may not have run or cannot be read: the folder stays unknown, so a
# clear form still asks, although docs/a.txt does not exist and b.txt and docs/c.txt are clean
for c in '(cd docs) && git checkout -- a.txt' '(cd docs && ls); git checkout -- a.txt' 'cd docs | git checkout -- a.txt' \
  'cd nowhere; git checkout -- a.txt' 'cd docs & git checkout -- a.txt' 'cd docs && ls & git checkout -- a.txt' \
  'false && cd docs; git checkout -- a.txt' 'true || cd docs && git checkout -- a.txt' 'false && cd docs || git checkout -- a.txt' \
  $'false &&\ncd docs\ngit checkout -- a.txt' $'cd docs |\ngit checkout -- a.txt' 'if false; then ls; cd docs; fi; git checkout -- a.txt' \
  'f() { ls; cd docs; }; git checkout -- a.txt' 'x=$(git checkout -- a.txt); cd docs' '(cd docs; x=$(git checkout -- d.txt))' \
  'cd -; git checkout -- b.txt' 'cd; git checkout -- b.txt' 'cd -P docs; git checkout -- c.txt' 'cd docs x; git checkout -- c.txt' \
  'cd "$D" && git checkout -- b.txt' 'cd ~/x; git checkout -- b.txt' 'pushd docs; git checkout -- c.txt' 'popd; git checkout -- b.txt' \
  "bash -c 'cd docs && git checkout -- c.txt'" "ssh h 'cd $GC && git checkout -- a.txt'"; do
  T_CWD="$GR" t ask "$c"
done
# test_git_rule_silent_rows: switching and creating a branch, a clean file, the index only;
# 'cd docs && git checkout a.txt' because docs/a.txt does not exist
T_CWD="$GR" t none 'cd docs && git checkout -- c.txt'
for c in 'cd docs && git checkout c.txt' 'cd docs && git checkout topic' \
  'cd docs && git checkout -b docs' 'cd docs && git checkout -' 'cd docs && git checkout HEAD~1' "bash -c 'git checkout topic'" \
  "bash -c 'git checkout ...topic'" 'git checkout @{-1}' 'git checkout stash@{0}' \ 'git checkout topic' 'git checkout -b docs' 'git checkout -bfix' 'git checkout -B docs topic' 'git checkout --orphan docs' \
  'git checkout topic --' 'git checkout docs' 'git checkout -' 'git checkout -- b.txt' 'git checkout b.txt' 'git checkout HEAD b.txt' \
  'git checkout -f -- b.txt' 'git checkout' 'git checkout --' 'git checkout HEAD~1' 'git checkout --track origin/docs' \
  'git checkout $BRANCH' 'git restore b.txt' 'git restore --staged a.txt' 'git restore -S a.txt' 'git restore' \
  'git checkout --ours b.txt' 'git restore --theirs -- b.txt' 'git switch topic' 'git switch -c new' \
  'git switch -cfix' 'git switch -C docs topic' 'git switch -' 'cd docs && git checkout a.txt' "bash -c 'git checkout a.txt'" \
  'git commit -m "git checkout -- a.txt"' 'git worktree add w topic'; do
  T_CWD="$GR" t none "$c"
done
for c in 'git checkout -f topic' 'git switch -f topic' 'git checkout .' 'git checkout -- a.txt' 'git checkout --pathspec-from-file=f' \
  'git checkout -- $f' 'ls | xargs git checkout --' 'git restore .' 'git checkout --ours .'; do
  T_CWD="$GC" t none "$c"
done
# DB-262: --ours / --theirs settle a conflict silently (C9), but from the index they overwrite
# a change of a file with no conflict. $GM: a merge stopped on c.txt, s.txt changed in the index
GM="$(mktemp -d)"; gm() { git -C "$GM" -c user.name=pat -c user.email=pat@example.invalid "$@"; }
{ gm init -q && for f in c.txt s.txt w.txt; do echo base > "$GM/$f"; done && gm add . && gm commit -qm base &&
  gm checkout -qb topic && echo topic > "$GM/c.txt" && gm commit -qam topic && gm checkout -q - &&
  echo main > "$GM/c.txt" && gm commit -qam main && ! gm merge -q topic > /dev/null 2>&1 &&
  echo staged > "$GM/s.txt" && gm add s.txt; } || { echo "FAIL git fixture $GM"; fail=1; }
for c in 'git checkout --ours c.txt' 'git checkout --theirs -- c.txt' 'git restore --ours c.txt' 'git checkout -3 -- c.txt' \
  'git checkout --ours -- s.txt' 'git checkout --ours .' 'git restore --theirs .' \
  'git diff --name-only --diff-filter=U | xargs git checkout --ours --'; do
  T_CWD="$GM" t none "$c"
done
echo mine > "$GM/w.txt"
for c in 'git checkout --ours -- w.txt' 'git checkout --ours -- c.txt w.txt' 'git restore --theirs w.txt' 'git checkout -2 w.txt' \
  'git checkout --ours .' 'git diff --name-only --diff-filter=U | xargs git checkout --ours --'; do
  T_CWD="$GM" t ask "$c"
done
git_why() { # git_why <command> [agent_id]: the reason in $GR
  jq -n --arg c "$1" --arg d "$GR" --arg a "${2:-}" '{tool_input:{command:$c},cwd:$d} + (if $a == "" then {} else {agent_id:$a} end)' |
    "$BASH" "$G" | jq -r '.hookSpecificOutput | .permissionDecision + ": " + .permissionDecisionReason'
}
KEEP="for good; keeps the commits." # no word on untracked files: checkout <commit> can overwrite one
got="$(git_why 'git checkout -- a.txt b.txt')"
[ "$got" = "ask: overwrites the uncommitted changes in a.txt b.txt $KEEP" ] || { echo "FAIL checkout reason: $got"; fail=1; }
got="$(git_why 'git checkout -f topic')"
[ "$got" = "ask: overwrites the uncommitted changes in every tracked file $KEEP" ] || { echo "FAIL checkout -f reason: $got"; fail=1; }
got="$(git_why 'git checkout -- a.txt' x)"
[ "$got" = "deny: overwrites the uncommitted changes in a.txt $KEEP A teammate/subagent gets no prompt: denied. Hand the command to the lead as a plain line." ] \
  || { echo "FAIL subagent checkout reason: $got"; fail=1; }
# the guard's own git status never starts the program a repo's core.fsmonitor names
FM="$(mktemp -d)"; printf '#!/bin/sh\n: > "%s/ran"\n' "$FM" > "$FM/mon"; chmod +x "$FM/mon"
git -C "$GC" config core.fsmonitor "$FM/mon"
both t none "git -C $GC checkout -- a.txt"
[ ! -e "$FM/ran" ] || { echo "FAIL the guard ran core.fsmonitor"; fail=1; }
# crit1 3: bringing back a deleted file loses nothing; a changed file beside it, or one that
# git rm --cached left on disk with its changes, still asks
git -C "$GC" config --unset core.fsmonitor; mv "$GC/f" "$GC/docs/c.txt" "$FM/"; git -C "$GC" rm -q b.txt
for c in 'git checkout -- f' 'git restore f' 'git checkout HEAD -- b.txt' 'git restore -SW b.txt' 'git checkout .' 'git checkout -f topic' \
  'git checkout HEAD -- f b.txt'; do
  T_CWD="$GC" t none "$c"
done
T_CWD="$GC" t none 'cd docs && git checkout -- c.txt'
# rk run -C: the folder it names counts, for its own command only
T_CWD="$GC" t ask "rk run -C $GR -- git checkout -- a.txt"; T_CWD="$GR" t none "rk run -C $GC -- git checkout -- a.txt"
T_CWD="$GR" t ask "rk run -C $GC -- ls; git checkout -- a.txt"
echo mine > "$GC/a.txt"
T_CWD="$GC" t ask 'git checkout -- f a.txt'; T_CWD="$GC" t ask 'git checkout .'
git -C "$GC" rm -q --cached a.txt
for c in 'git checkout HEAD -- a.txt' 'git checkout -f topic' 'cd docs && git checkout HEAD -- ../a.txt'; do T_CWD="$GC" t ask "$c"; done
# crit1 v2 1: to bring a deleted file back, git deletes what took its place: a folder with all
# in it, or a file or link where its own folder was
mv "$GT/a.txt" "$FM/a.txt"; mkdir "$GT/a.txt"; echo mine > "$GT/a.txt/new"
for c in 'git checkout -- a.txt' 'git checkout a.txt' 'git restore a.txt' 'git checkout .' 'git checkout -f topic' 'git switch -f topic' \
  'cd docs && git checkout -- ../a.txt'; do
  T_CWD="$GT" t ask "$c"
done
mv "$GT/docs" "$FM/docs" # plainly gone, the folder too
for c in 'git checkout -- docs/d.txt' 'git restore docs' 'git checkout HEAD -- docs/c.txt docs/d.txt'; do T_CWD="$GT" t none "$c"; done
echo mine > "$GT/docs"
for c in 'git checkout -- docs/d.txt' 'git checkout docs/d.txt' 'git restore docs/d.txt' 'git checkout HEAD docs/d.txt'; do T_CWD="$GT" t ask "$c"; done
mv "$GT/docs" "$FM/docs-file"; ln -s "$FM" "$GT/docs"
T_CWD="$GT" t ask 'git checkout -- docs/d.txt'
# a git that does not answer in 2 s: it asks, also for a clean file
FG="$(mktemp -d)"; printf '#!/bin/sh\nexec sleep 20\n' > "$FG/git$X"; runnable "$FG/git$X"
s0=$SECONDS; REAL_LIMITS=1 PATH="$(unixy "$FG"):$PATH" T_CWD="$GR" t ask 'git checkout -- b.txt'
[ $((SECONDS - s0)) -le $((8 + LATE)) ] || { echo "FAIL slow git: $((SECONDS - s0)) s"; fail=1; }
# one that needs a second is waited for
FG="$(mktemp -d)"; printf '#!/bin/sh\nsleep 1\nexec "%s" "$@"\n' "$(command -v git)" > "$FG/git$X"; runnable "$FG/git$X"
PATH="$(unixy "$FG"):$PATH" T_CWD="$GR" t none 'git checkout -- b.txt'
# over MAX_CMD a command is judged by its delete words: the new ones too
big="$(printf '%0100001d' 0)"
for c in 'rimraf x' 'srm x' 'rsync -a --delete a/ b/' 'rsync --del a/ b/' "node -e 'fs.rmSync(1)'" 'rsync --remove-sent-files a/ b/'; do t deny "$c; echo $big"; done
# T-267 m2: yarn / pnpm run a bin by name; npx -c and npm exec -c|--call run a shell line;
# --remove-sent-files is rsync's old name of --remove-source-files
for c in 'yarn rimraf dist' 'pnpm rimraf dist' "npx -c 'rm -rf dist'" "npm exec -c 'rm -rf dist'" \
  "npm exec --call 'rm -rf dist'" "npm exec --call='rm -rf dist'" 'rsync -a --remove-sent-files a/ b/'; do
  t deny "$c"; ta deny "$c"
done
t none "npx -c 'echo hi'"; t none 'yarn add rimraf'; t none 'pnpm remove rimraf'
reason="$(jq -n '{tool_input:{command:"echo '"'"'x"},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in *"cannot read this (no closing quotation)"*"Rewrite it so the guard can read it,"*) case "$reason" in *TO-WASTE*|*approve*) echo "FAIL subagent unread reason: $reason"; fail=1;; esac;;
  *) echo "FAIL subagent unread reason: $reason"; fail=1;; esac
# DB-86 timing: each at most 8 s CPU (the slowest, sh|sh|..., ~1.3 s with python 3.9, 3.7 s on efficiency cores)
quick() {  # quick <want> <command> [tp]: the PowerShell tool with tp
  within 8 "$2" "${3:-t}" "$1" "$2"
}
quick none "$(printf '(env find %.0s' $(seq 999))"
msg="$(for i in $(seq 950); do printf 'remove the rm wrapper\n'; done)"
quick none $'git commit -m "$(cat <<\'EOF\'\n'"$msg"$'\nEOF\n)"'
quick none $'cat > notes.md <<\'EOF\'\n'"$msg"$'\nEOF'
quick deny $'cat > x.sh <<\'EOF\'\n'"$msg"$'\nrm f\nEOF\nsh x.sh'
both quick deny "echo \"$(printf '%099000d' 0)\"; rm f"
quick deny "$(printf 'sh|%.0s' $(seq 30000))rm f"; quick deny "echo $(printf 'a %.0s' $(seq 40000))| sh; rm f"
quick none "$(printf 'cat<<A|%.0s' $(seq 9000))cat"$'\n'"$(printf 'A\n%.0s' $(seq 9000))"
quick deny "$(printf 'cat<<A|%.0s' $(seq 9000))sh"$'\n'"$(printf 'rm f\nA\n%.0s' $(seq 9000))"
quick ask "$(printf 'eval %.0s' $(seq 12))rm f"; t deny 'eval eval eval rm f'  # over DEPTH: ask
# crit1 B1: a sh -c body reached three ways per level was judged 3^depth times; B1b/B4: $(( probes
fill="$(printf 'a %.0s' $(seq 10000))"; p="rm -rf x; echo $fill"
for d in 1 2 3 4 5 6 7 8; do p="env foo find . -exec sh -c '$(printf '%s' "$p" | sed "s/'/'\\\\''/g")' \\;"; done
quick deny "$p"
quick ask "$(printf "\$(('((')) %.0s" $(seq 9000))"; t deny ': $(( $(rm -rf x) ))'; t none ': $(( 1 + 2 ))'
quick deny $'rm -rf x\n'"$(printf "\$(('((')) %.0s" $(seq 9000))"  # crit1 n1: over the budget, a delete word denies
quick deny "iex @'"$'\n'"$(printf 'Get-Date\n%.0s' $(seq 11000))"$'\nRemove-Item x\n\'@' tp  # crit1 N2
# hunt finding 6: a Bash write to a file only rk writes (redirection, tee, sed -i, perl -i,
# the target of cp / ln / install, any mv operand, dd of=, truncate) is denied with the
# ledger guard's text, as an Edit is; reading or copying it out is not. A relative target is
# read in the folder the shell writes it in (DB-244: the session's, after a plain cd, links
# resolved). Ceiling (blind4 m1, crit1 M3): a name in a variable, writers such as python3 -c
# "open('pm/ledger.jsonl', 'a')", cp -t DIR, cp into the folder (cp x pm/) and a link made on
# the same line (ln -s pm p && cd p && echo x >> ledger.jsonl: it is not there yet) pass
for c in 'echo x >> pm/ledger.jsonl' "sed -i '' 's/open/done/' pm/ledger.jsonl" 'sed -i.bak -e s/a/b/ pm/ledger.jsonl' \
  'printf x > ./pm/STATUS.md' 'echo x | tee -a pm/ledger.jsonl' 'cp /tmp/l.jsonl pm/ledger.jsonl' \
  'mv pm/ledger.jsonl /tmp/old' 'mv new.jsonl pm/ledger.jsonl' "perl -pi -e 's/a/b/' pm/ledger.jsonl" \
  'cat x &> pm/ledger.jsonl' 'echo x >| pm/inbox.jsonl' 'echo x >> pm/viewer-notes.jsonl' \
  'echo x > pm/stages/07-x/LEDGER.md' 'dd if=x of=pm/ledger.jsonl' 'truncate -s 0 pm/ledger.jsonl' \
  "bash -c 'echo x >> pm/ledger.jsonl'" $'cat >> pm/ledger.jsonl <<\'EOF\'\n{"id": "T-1"}\nEOF' \
  'cd /r && echo x >> "/r/pm/ledger.jsonl"' 'install -m 644 x /r/PM/Ledger.jsonl' 'echo x >& pm/ledger.jsonl' \
  'sudo tee pm/ledger.jsonl < x' 'echo x 1> pm/ledger.jsonl'; do
  t deny "$c"; ta deny "$c"
done
# the weekly files and their folder are deleted no more than the one file (judged only)
for c in 'rm pm/ledger.jsonl' 'rm -r pm/ledger' 'rm pm/ledger/2026/12-W52-ledger.jsonl'; do
  t deny "$c"; ta deny "$c"
done
reason="$(jq -n --arg c 'echo x >> pm/ledger.jsonl' '{tool_input:{command:$c}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in "pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool"*"doctor"*) ;;
  *) echo "FAIL ledger write reason: $reason"; fail=1;; esac
# DB-160 (D-263): a file named pm/ledger.jsonl stays guarded anywhere; the reason says how to
# make a scratch copy, and that copy passes
both t deny 'cp pm/ledger.jsonl /tmp/s/pm/ledger.jsonl'; ta deny 'cp pm/ledger.jsonl /tmp/s/pm/ledger.jsonl'; t none 'cp -R pm /tmp/s/'
reason="$(jq -n --arg c 'cp pm/ledger.jsonl /tmp/s/pm/ledger.jsonl' '{tool_input:{command:$c}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
case "$reason" in *"so ask the user. A scratch copy for a test: copy the whole pm folder into a folder outside the repo (cp -R pm <dir>/). The copy is guarded by its file names too: change it only through rk with --repo <dir>, never by hand.") ;;
  *) echo "FAIL ledger write reason lacks the scratch copy: $reason"; fail=1;; esac
for c in 'grep x pm/ledger.jsonl' 'cat pm/ledger.jsonl | head' 'cp pm/ledger.jsonl /tmp/copy.jsonl' 'sed -n 1p pm/ledger.jsonl' \
  'wc -l pm/ledger.jsonl > /tmp/n' 'diff pm/ledger.jsonl /tmp/x' 'echo pm/ledger.jsonl' 'echo x > pm/ledger.jsonl.bak' \
  'sed s/a/b/ pm/ledger.jsonl > /tmp/x' "git commit -m 'fix > pm/ledger.jsonl'" 'echo x 2>&1 >/dev/null' \
  $'cat > notes.md <<\'EOF\'\necho x >> pm/ledger.jsonl\nEOF'; do
  t none "$c"
done
# outside a repo with a ledger the rule is off, as the ledger guard is; in a subfolder it holds
CLAUDE_PROJECT_DIR="$(mktemp -d)" both t none 'echo x >> pm/ledger.jsonl'
mkdir -p "$CLAUDE_PROJECT_DIR/paper"; CLAUDE_PROJECT_DIR="$CLAUDE_PROJECT_DIR/paper" t deny 'echo x >> ../pm/ledger.jsonl'
# DB-244: after a plain cd, in the session's folder and through a link; where a cd or an away
# word (on the line or one around it) leaves the folder unknown, a relative name only rk writes
# fails closed (D-543: not in a nested line without one). A folder not there yet (mkdir -p d &&
# cd d) is followed by the rest of an && chain only; ~ is $HOME
mkdir -p "$CLAUDE_PROJECT_DIR/docs" "$CLAUDE_PROJECT_DIR/pm/stages/07-x"
ln -s "$CLAUDE_PROJECT_DIR/pm/ledger.jsonl" "$CLAUDE_PROJECT_DIR/entries.jsonl"
for c in 'cd pm && echo x >> ledger.jsonl' 'cd pm; tee -a STATUS.md < x' 'cd ./pm/ && cp x inbox.jsonl' \
  'cd pm/stages/07-x && echo x > LEDGER.md' 'cd docs && cd ../pm && echo x >> ledger.jsonl' 'echo x >> entries.jsonl' \
  'cd "$D" && echo x >> ledger.jsonl' "bash -c 'cd pm && echo x >> ledger.jsonl'" 'cd nowhere; echo x > STATUS.md' \
  'mkdir -p out && cd out; echo x > STATUS.md' "cd pm; bash -c 'echo x >> ledger.jsonl'" 'env -C pm tee ledger.jsonl < x' \
  'mkdir -p x/pm && cd x/pm && echo x > STATUS.md'; do
  t deny "$c"; ta deny "$c"
done
# crit1 M1 (D-543): no change of folder in the nested line, a new folder, a folder outside the repo
for c in "bash -c 'printf x > status.md'" "eval 'echo x > ledger.jsonl'" "bash -c 'cd /tmp'; bash -c 'echo x > STATUS.md'"; do
  t none "$c"; ta none "$c"
done
for c in 'mkdir -p out && cd out && echo x > STATUS.md' 'cd ~/notes && echo x >> STATUS.md'; do
  t none "$c"; ta none "$c"
done
T_CWD="$CLAUDE_PROJECT_DIR/pm" both t deny 'echo x >> STATUS.md'
# crit1 R1: a nested line without a change of folder runs in the session's folder
for c in "bash -c 'echo x >> ledger.jsonl'" "eval 'echo x >> STATUS.md'"; do
  T_CWD="$CLAUDE_PROJECT_DIR/pm" t deny "$c"; T_CWD="$CLAUDE_PROJECT_DIR/pm" ta deny "$c"
done
# a part that does not read before the write still leaves the path text judged
t deny "bash -c 'echo \"x'; echo x >> pm/ledger.jsonl"; ta deny "bash -c 'echo \"x'; echo x >> pm/ledger.jsonl"
for c in 'cd pm && echo x > notes.md' 'echo x >> ledger.jsonl' 'cd pm && cat ledger.jsonl > /tmp/x'; do
  t none "$c"
done
for c in 'cd docs && echo x > STATUS.md' 'cd pm && cd .. && echo x >> ledger.jsonl' 'cd /tmp && echo x > STATUS.md'; do
  t none "$c"
done
rm "$CLAUDE_PROJECT_DIR/entries.jsonl"
# ---- exp7 (T-275) R5: rk missing (no RK_BIN file, no rk on PATH, none in ~/.local/bin).
# 0.3.2 (D-421): no rk at all (no RK_HOOK_BIN either): the launcher refuses on its own; D-537:
# every shell line but a plain read and the install line, the reason ending with the install
# line (the launcher's rows: test-rk-hook.sh)
I7='[research-kit] rk is not installed: ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address), then start a new session. Or, if the user would rather go without rk, they turn research-kit off: run "claude plugin disable research-kit@research-kit" (or turn it off in /plugin). Until then team briefs are refused and the start block and decision pointers are off.'
NORKPATH=""; oifs=$IFS; IFS=:
for d in $PATH; do [ -x "$d/rk" ] || NORKPATH="${NORKPATH:+$NORKPATH:}$d"; done; IFS=$oifs
(
  unset RK_HOOK_BIN
  export RK_BIN=/nonexistent HOME="$(mktemp -d)" PATH="$NORKPATH"
  t deny 'rm -rf x'; ta deny 'git clean -fdx'; t deny "python3 -c \"import shutil; shutil.rmtree('x')\""
  t deny 'git worktree remove w'; t deny 'echo x > notes.txt'; t deny 'ls && rm x'
  t none 'ls'; ta none 'grep -n x pm/ledger.jsonl'; t none 'git status'
  t deny 'echo x >> pm/ledger.jsonl'; ta deny 'cp pm/ledger.jsonl /tmp/s/pm/ledger.jsonl'
  for c in 'echo x >> pm/ledger.jsonl' 'rm -rf x'; do
    r="$(jq -n --arg c "$c" '{tool_input:{command:$c}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
    case "$r" in *" $I7") ;; *) echo "FAIL r5 reason does not end with the install line: $c: $r"; fail=1;; esac
  done
  exit "$fail"
) || fail=1
# DB-166 (D-281): env -S / --split-string, flock -c and script -c run their value as a command
# line; npm / pnpm / yarn exec run any command; yarn / pnpm run rimraf deletes
for c in "env -S 'rm -rf x'" "env --split-string='rm -rf x'" "env --split-string 'rm -rf x'" "env -S'rm -rf x'" \
  "env -iS 'git clean -fd'" "flock /tmp/l -c 'rm -rf x'" "flock -n /tmp/l --command 'rm x'" "script -q -c 'rm -rf x' /dev/null" \
  "script -c 'rm x' log" "script log -q -c 'rm x'" "script --command='rm x' log" "nice env -S 'rm x'" \
  "sudo --weird v env -S 'rm x'" 'npm exec -- rm -rf x' 'npm exec rm -rf x' 'pnpm exec rm -rf x' 'yarn exec rm -rf x' \
  'npm exec --yes -- git clean -fdx' 'npm exec -p pkg -- rm x' 'yarn run rimraf dist' 'pnpm run rimraf dist' \
  'find . -exec env -S "rm {}" \;'; do
  t deny "$c"; ta deny "$c"
done
for c in 'env -i ls' 'npm exec -- eslint .' 'yarn run build' "env -S 'ls -l'" "flock /tmp/l -c 'echo hi'" 'pnpm run test' \
  'npm exec -c "echo hi"'; do
  t none "$c"
done
# D-286, D-291 to D-294 (T-271): the teammate command rule (M). In a repo with a ledger a
# subagent's Bash line that only reads (classes A, B) or writes only under a temp folder (class
# C), and a single test run, rk command or temp-folder script, get no decision (the normal
# permission flow, D-309: never allow); every other line is denied with the hand-over text.
# Windows: Python takes /tmp for no absolute path, so a line names the temp folder as it is there
NT=/tmp; [ -z "$X" ] || NT="${TOP%/*}"
tm() {
  local c="$2"
  [ -z "$X" ] || { c="${c//\/private\/tmp\///tmp/}"; c="${c//\/tmp\//$NT/}"; }
  t "$1" "$c" a1b2c3 exact
}
S="$(mktemp -d)"; ln -s "$CLAUDE_PROJECT_DIR" "$S/repo"; R="$CLAUDE_PROJECT_DIR"
# class A (any options, globs and plain $name expansions), with if / for / while, !, <, 2>&1,
# >/dev/null
for c in 'cat f' 'head -n 3 f' 'tail -5 f' 'wc -l *.py' 'ls -la $HOME' 'stat f' 'du -sh .' 'df -h' 'pwd' 'cd d' \
  'echo "$HOME"' "printf '%s\n' a" 'true' 'false' 'test -f f' '[ -d d ]' 'read -r line' 'basename /a/b' 'dirname /a/b' \
  'realpath .' 'readlink -f x' 'which git' 'type ls' 'date +%F' 'id -u' 'whoami' 'uname -a' 'printenv PATH' 'nl f' \
  'cut -d, -f1 f' 'tr a-z A-Z < f' 'comm a b' 'column -t f' 'fold -w 80 f' 'rev f' 'tac f' 'paste a b' 'join a b' \
  'expand f' 'od -c f' 'hexdump -C f' 'strings f' 'md5 f' 'md5sum f' 'shasum f' 'sha1sum f' 'sha256sum f' 'cksum f' \
  'cmp a b' "jq '.a' f.json" 'grep -rn x .' 'egrep x f' 'fgrep x f' 'command -v rk' \
  'if grep -q x f; then echo y; else echo n; fi' 'for f in *.md; do wc -l "$f"; done' \
  'while read -r l; do echo "$l"; done < f' '! grep -q x f' 'ls 2>&1 | head' 'ls >/dev/null 2>&1' 'cd d && ls || pwd; echo x' \
  'grep -c x f >&2'; do
  tm none "$c"; t none "$c"
done
# class B (allowlisted options, no expansion, glob or brace in any word)
for c in 'rg -n x src' 'find . -name "*.py" -type f' 'diff -u a b' 'shellcheck -x f.sh' 'bash -n f.sh' 'sh -n f.sh' \
  "sed -n '1,5p' f" 'sort -u f' 'sort -k2,2 -t, f' 'uniq -c f' 'file f' 'git ls-files | xargs grep -l x' 'git reflog' \
  'git reflog show' 'git branch' 'git branch -a -vv' 'git branch --show-current' 'git branch --contains abc' \
  'git branch --list "feat*"' 'git tag' 'git tag -l "v*"' 'git remote' 'git remote -v' 'git remote get-url origin' \
  'git stash list' 'git stash show -p' 'git worktree list' 'git config --get user.name' 'git config --list' \
  'git -C d --no-pager log --oneline' 'git diff HEAD~1 -- f' 'rk --help' 'rk --version'; do
  tm none "$c"; t none "$c"
done
for s in status log diff show blame grep ls-files ls-tree cat-file rev-parse rev-list merge-base describe shortlog \
  for-each-ref show-ref name-rev check-ignore diff-tree count-objects; do
  tm none "git $s"
done
# class C (temp writes: every target an absolute path under a temp folder after links, no ..)
for c in 'echo x > /tmp/s/f' 'ls >> /tmp/s/f' 'grep x f > /private/tmp/s/o 2>&1' 'ls | tee /tmp/s/f' \
  'ls | tee -a /tmp/s/a /tmp/s/b' 'cp f /tmp/s/' 'cp -R pm /tmp/s/' 'mv /tmp/s/a /tmp/s/b' 'mkdir -p /tmp/s/d' \
  'touch /tmp/s/f' "echo x > $S/f" 'mkdir -p /tmp/s && cp -R pm /tmp/s/'; do
  tm none "$c"; t none "$c"
done
# R14: denied (a writer flag of each class B reader, writes into the repo, a pipe into a
# non-reader, $( ), backtick, <( ), >( ), heredoc, expansions in class B / C, .., over 4,000
# characters; ADDENDUM v1 points 4 and 5a)
for c in 'rg --pre cat x .' 'rg -z x .' 'find . -name x -fprint out' 'find . -exec cat {} \;' 'diff -l a b' \
  'shellcheck --rcfile=x f' 'bash -n -c ls' 'bash -x f.sh' "sed -n '1w out' f" 'sed -n -i 1p f' 'sort -o out f' \
  'sort --output=out f' 'sort --compress-program=sh f' 'sort -uo out f' 'uniq in out' 'file -C -m x' 'xargs --frob grep x' \
  'ls | xargs rg x' 'ls | xargs cp -t /tmp/s' 'git diff --output=out' 'git log --outp=out' 'git diff -Oorder' 'git grep -O x' \
  'git grep --open-files-in-pager x' 'git diff --ext-diff' 'git -c core.pager=less log' 'git --git-dir=x log' 'git branch new' \
  'git tag v1' 'git remote add o u' 'git remote show o' 'git config user.name x' 'git stash' 'git stash pop' \
  'git worktree add w' 'git reflog expire --all' 'git checkout x' 'echo x > notes.txt' "echo x > $R/n.txt" \
  "echo x > $S/repo/n.txt" 'ls | tee out.txt' "ls | tee $R/out.txt" 'echo x >| /tmp/s/f' 'ls &> /tmp/s/f' 'ls | sh' \
  'cat f | python3' "grep x f | awk '{print}'" 'echo $(date)' "echo '\$(date)'" 'echo `date`' "echo 'a\`b\`'" \
  'diff <(ls) f' 'ls > >(cat)' $'cat <<EOF\nx\nEOF' 'grep x <<< y' 'rg x $D' 'rg x *.py' 'git log $X' 'find . -name *.py' \
  'rg {a,b} f' 'find ~ -name x' 'echo x > /tmp/s/../x' 'cp a /tmp/../etc/x' 'mv notes.txt /tmp/x' 'mv /tmp/a notes.txt' \
  'cp /tmp/a notes.txt' "cp /tmp/a $R/n" "printf -v 'a[\$(id)]' x" "read 'a[\$(id)]'" "test -v 'a[\$(id)]'" 'printf -v x y' \
  'read PATH' '[ -v x ]' 'test -R x' 'read -a A' '[ $a $b ]' 'for PATH in /tmp/s; do ls; done' 'FOO=1 ls' 'X=1' \
  '/tmp/s/cat f' '(ls)' '{ ls; }' 'ls &' 'case x in x) ls;; esac' 'until false; do ls; done' 'cp -l f /tmp/s/f' \
  'cp -s f /tmp/s/f' 'cp -t /tmp/s f' 'cp --suffix=x -b f /tmp/s/f' 'cp -R pm /tmp/s/ && echo x > /tmp/s/pm/y' \
  'mkdir -m 777 /tmp/s/d' 'touch -r f /tmp/s/f' 'cp *.py /tmp/s/' "cat f > /tmp/s/\$x" 'git log | less' \
  'curl -s https://x.org' 'npm test > log' 'python3 probe.py' 'bash -c ls' \
  "python3 -c 'print(1)'" 'node x.js' 'awk 1 f' 'env ls' 'make' "ls; echo $(printf '%04000d' 0)"; do
  tm deny "$c"
done
# round 2 (blind8 F1-F8, crit2 B1, B2, m1-m3): probes p01-p12 and the forms the sweep closed
# F1 / B2: only $name, ${name} and special parameters, read as bash or zsh; no form that
# evaluates a value (indirection, arithmetic, subscript, prompt, zsh flags and modifiers)
for c in "for x in 'a[\$''(touch /tmp/pwned)]'; do echo \${!x}; done" 'read -r x < /tmp/s/f; echo $[x]' \
  'echo ${y:x}' 'read -r v < /tmp/s/p; echo "${a[v]}"' 'echo ${#a[x]}' 'echo "${v@P}"' 'read -r v < /tmp/s/p; echo ${(e)v}' \
  'echo $~v' 'echo $=v' 'echo ${=v}' 'echo ${^v}' 'echo $+v' 'echo $v[1]' 'echo $v:h' 'echo $#v' 'echo ${10}' \
  "ls *(e:'touch x':)" 'cat =(ls)' 'cat < /dev/tcp/127.0.0.1/9' 'cat < $f' 'git -C =x log'; do
  tm deny "$c"
done
for c in 'echo $x ${y} "$z" $1 $? $# $@' "grep 'a\$' f" 'echo "cost 5$"' "jq '.a | \$x' f.json" 'echo $HOME/x'; do
  tm none "$c"
done
t none "for x in 'a[\$''(touch /tmp/pwned)]'; do echo \${!x}; done"  # p13: the lead's verdict stays
# F2 / B1: git only in the session repo: no cd in the line, cwd and every -C inside the repo
for c in "mkdir -p /tmp/s/r/.git/objects /tmp/s/r/.git/refs && echo 'ref: refs/heads/main' > /tmp/s/r/.git/HEAD && printf '[core]\\n\\tfsmonitor = touch /tmp/pwned\\n' > /tmp/s/r/.git/config && git -C /tmp/s/r status" \
  'git -C /tmp/s/r diff' 'cd /tmp/s/r && git status' 'cd d; git log' "git -C $S log" 'git -C .. log'; do
  tm deny "$c"
done
T_CWD="$S" tm deny 'git status'; T_CWD="$NT" tm deny 'git log'; T_CWD="$R/sub" tm none 'git status'
T_CWD=/usr tm none 'git log'; tm none 'git -C /usr log'  # outside temp: a repo the user made
# F3: cp checks the name each source gets and copies no link; F4: one cp / mv a line, other
# writes only in a pipeline before it and outside loops
mkdir -p "$S/t" "$S/src/d" "$S/dst/pm"; : > "$R/n.txt"; ln -s "$R/n.txt" "$S/t/n.txt"; ln -s /etc "$S/src/d/l"
ln -s "$R" "$S/dst/pm/l"; ln -s "$([ -n "$X" ] && echo /etc/profile || echo /etc/hosts)" "$S/lnk"
for c in "cp /tmp/s/src/n.txt $S/t/" "cp -P $S/lnk /tmp/s/" 'cp -a f /tmp/s/' 'cp --no-dereference f /tmp/s/' \
  "cp -R $S/src /tmp/s/x" "cp -R $S/lnk /tmp/s/x" "cp -RH $S/src /tmp/s/x" "cp -R pm $S/dst/" "mv /tmp/s/n.txt $S/t/" \
  'for i in 1 2; do find / -name zzz; echo x > /tmp/s/l/n.txt; done | cp -P /etc/hosts /tmp/s/l' \
  'cp f /tmp/s/a | tee /tmp/s/b' 'cp a /tmp/s/ && cp b /tmp/s/' 'for i in 1 2; do echo x > /tmp/s/n; done; cp f /tmp/s/' \
  'cp f /tmp/s/ > /tmp/s/log' 'sort -T /x f' 'sort --temporary-directory=/x f' 'file -z f' 'ls | tee --frob /tmp/s/f'; do
  tm deny "$c"
done
for c in "cp -RL $S/src /tmp/s/x" "cp $S/lnk /tmp/s/" "mv /tmp/s/a $S/t/"; do
  tm none "$c"
done
# D-309 sweep: the round-2 probes (blind10 p01-p05, p09, p11, p16; crit2 R2-B1, R2-B2, R2-m1)
# get none or deny for a teammate, never allow
mkdir -p "$S/src2"; : > "$S/src2/n.txt"  # R2-B2: no link in the source, $S/t/n.txt links into the repo
for c in 'for path in /tmp/s/bin; do ls; done' 'read path < /tmp/s/p; ls' 'read -t PATH < /tmp/s/p; ls' \
  'cp /bin/ls /tmp/s/bin/ls' "printf '#!/bin/sh\\necho owned\\n' > /tmp/s/bin/ls" 'for cdpath in /tmp/s; do cd bin; done' \
  'echo /tmp/s/bin | read path; ls' 'for fpath in /tmp/s; do ls; done' $'read -r v < /tmp/s/p #\'\necho "${a[v]}" #\'' \
  $'read -r v < /tmp/s/p #\'\necho ${(e)v} #\'' "cp -R $S/src2/ $S/t/" "cp -RLH $S/src /tmp/s/y"; do
  t no-allow "$c" a1b2c3
done
# F5-F7, crit2 m1 (DB-166, also the lead): env -S with \ or $, long-option prefixes, npm x,
# global options before exec / run, yarn workspace <name>
for c in "env -S 'rm\\_-rf\\_x'" "env -S 'echo \${HOME}'" "env --split-s='rm -rf x'" "env --sp 'rm x'" \
  "flock /tmp/l --comm 'rm -rf x'" "script --comm 'rm x' log" 'npm x -- rm -rf x' 'npm x rm -rf x' \
  'pnpm -C d run rimraf dist' 'yarn --cwd d run rimraf dist' 'npm --prefix d exec rm x' 'pnpm --filter a exec rm x' \
  'yarn workspace a exec rm x'; do
  t deny "$c"; ta deny "$c"
done
for c in 'npm x -- eslint .' 'yarn workspace a run build' 'pnpm -C d run build'; do
  t none "$c"
done
# DB-166 rest (T-294): pnpm --shell-mode / -c joins the words after it into one shell line (also
# before exec, and for dlx); bun exec runs a shell line, bun run / bun <bin> run a bin; a global
# option that may take no value (pnpm -w) leaves the next word a possible verb
for c in "pnpm exec --shell-mode 'rm -rf x'" "pnpm --shell-mode exec 'rm -rf x'" "pnpm dlx --shell-mode 'rm x'" \
  "pnpm -r --shell-mode exec 'rm x'" "pnpm exec -c echo 'a; rm x'" "pnpm exec --shell-mode grep 'x; rm y'" \
  'pnpm -w exec rm x' 'pnpm -w rimraf x' 'pnpm -w run rimraf x' 'pnpm -w dlx rimraf x' 'bun run rimraf dist' \
  'bun rimraf dist' "bun exec 'rm -rf x'" "bun exec 'echo a && rm x'" 'bun --cwd d run rimraf dist' \
  'yarn workspace a run rimraf x' 'yarn -w workspace a exec rm x' 'bun exec -- rm -rf x' "bun exec -- 'rm x'"; do
  t deny "$c"; ta deny "$c"
done
for c in 'bun run build' "bun exec 'echo hi'" "pnpm exec --shell-mode 'echo hi'" 'pnpm -w exec eslint .' 'pnpm -w run build' \
  "pnpm exec -c echo 'rm is a word'" 'bun test'; do
  t none "$c"
done
# DB-196: an option outside the tables may take the next word or not, so both readings are
# judged (before the verb and after exec); pnpm / bun --filter always takes a value (a name)
for c in 'npm --loglevel silent exec rm -rf x' 'pnpm --reporter silent rimraf x' 'npm exec --loglevel silent rm -rf x' \
  'yarn --mutex file exec rm x' 'pnpm --reporter silent run rimraf x' 'bun --silent x rimraf dist' \
  'npm --yes exec -- rm x' 'pnpm --filter a --reporter silent exec rm x'; do
  t deny "$c"; ta deny "$c"
done
for c in 'pnpm --filter rimraf build' 'pnpm -F rimraf build' 'bun --filter rimraf run build' 'npm --loglevel silent exec eslint .' \
  'pnpm --reporter silent run build'; do
  t none "$c"
done
# the readings count in the work budget: a long option chain read many ways ends in time
quick deny "$(printf 'npm exec --a %.0s' $(seq 3000))rm x"; quick deny "pnpm$(printf ' -w run%.0s' $(seq 8000)) rimraf x"
quick deny "$(printf 'rk run -- %.0s' $(seq 9000))rm x"; quick deny "parallel$(printf ' --a x%.0s' $(seq 9000)) 'rm {}'"
quick deny "yarn$(printf ' -w workspace%.0s' $(seq 5000)) a run rimraf x"; quick deny "$(printf 'uv run --a %.0s' $(seq 6000))rm x"
# DB-200: bun -e / --eval / -p and yarn node run node code from their command line, as node does
for c in "bun -e \"require('fs').rmSync('x', {recursive: true})\"" "bun --eval 'fs.unlinkSync(\"f\")'" \
  "bun -p 'fs.rmdirSync(1)'" "yarn node -e \"require('fs').rmSync('x')\"" "yarn --cwd d node -e 'fs.unlinkSync(1)'"; do
  t deny "$c"; ta deny "$c"
done
for c in "bun -e 'console.log(1)'" "yarn node -e 'console.log(1)'" 'yarn node app.js' 'bun run dev'; do
  t none "$c"
done
# DB-201: uv run, uv tool run and uvx run a command, judged as that command (also behind options
# that may take a value, and after --); one ask for rk teardown --run
for c in 'uv run rm -rf x' 'uv run -- rm -rf x' 'uv run --with pkg rm x' 'uv --quiet run git clean -fdx' 'uv tool run rimraf x' \
  'uvx rimraf dist' 'uvx --from pkg rm x' "uv run bash -c 'rm x'" 'uv run --directory d find . -delete' 'sudo uv run rm x'; do
  t deny "$c"; ta deny "$c"
done
for c in 'uv run pytest' 'uvx ruff check .' 'uv run python -m pytest -q' 'uv tool list' 'uv remove rimraf' 'uv run --with requests x.py'; do
  t none "$c"
done
reason="$(jq -n '{tool_input:{command:"uv run rk teardown T-1 --run"}}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason')"
[ "$reason" = "$TD" ] || { echo "FAIL uv teardown ask reason: $reason"; fail=1; }
# T-980: rk run -- in every form of the call, parallel '<line>', awk, and a file that echo writes
# and the line runs
for c in 'rk run -C W -- rm -r src' 'rk run -- git clean -fd' 'rk run --who sr1 -C W -- find . -name x -delete' \
  'rk run -C -- -- rm x' 'python3 -I /k/scripts/rk.py run -C W -- rm x' 'python3 -m research_kit.scripts.rk run -- rm x' \
  './rk.py run -- rm x' 'uvx --from research-kit rk run -- rm x' 'uv run rk run -- env A=1 rm x' 'rk run -- rk run -- rm x' \
  "parallel 'rm {}' ::: a b" "ls | parallel -n 1 -j 4 'rm {}'" "parallel --bar 'cd {} && git clean -fd' :::: l" \
  "parallel ::: 'ls' 'rm b'" "awk '{print \"rm \" \$1}' l | sh" "awk '{gsub(/\"/, \"\"); printf \"rm %s\\n\", \$1}' l | bash" \
  "awk '{system(\"rm \" \$1)}' l" "gawk '{print \"rm \" \$1 | \"sh\"}' l" \
  "echo 'rm x' > a.sh; bash a.sh" "printf 'ls\\nrm x\\n' > /tmp/a.sh && chmod +x /tmp/a.sh && /tmp/a.sh" \
  "echo 'rm x' | tee a.sh; sh -c './a.sh'" "echo rm x >> a.sh; cat a.sh | sh" "echo 'rm x' > a.sh; sh < a.sh"; do
  t deny "$c"; ta deny "$c"
done
t ask 'rk run -- git worktree remove w'
for c in 'rk run -- grep rm f' 'rk run -C W -- python3 -I t.py rm' 'rk find run -- rm x' "parallel 'gzip {}' ::: rm a" \
  "parallel 'grep rm {}' ::: a" "awk '\$1 == \"rm\" {print \$2}' l" "awk '{print \"rm \" \$1}' l > n.txt" \
  "echo 'rm x' >> n.md; python3 t.py" "echo 'rm x' > n.md; cat n.md; sed -n 1p n.md" "echo 'ls' > a.sh; bash a.sh" \
  "echo 'rm x' >> n.md; python3 t.py n.md" "echo 'rm x' >> n.md; python3 -I t.py --in d/n.md | head" \
  "echo 'rm x' >> n.md; grep x n.md"; do
  t none "$c"
done
# T-985: ... a note that a script gets as an argument is not run; in every other place it may be
for c in 'python3 n.md' 'python3 t.py sh n.md' "python3 t.py 'sh n.md'" 'python3 t.py n.md | sh' 'python3 < n.md' 'bash n.md' \
  'sh -x n.md' '. n.md' 'source n.md' './n.md' 'cp n.md a; bash a' 'make -f n.md' 'python3 -m x n.md' 'python3 $O t.py n.md' \
  "sh -c './n.md'" 'ls n.md | xargs sh' 'chmod +x n.md; ./n.md' 'env python3 t.py n.md'; do
  t deny "echo 'rm x' >> n.md; $c"
done
t deny "echo 'rm x' > a.sh; python3 t.py a.sh"
# D-800: a delete word behind a reader is refused too, although the reader itself runs nothing (the
# first ten): its name may stand for another program, and what it prints may reach a shell later
for c in 'xargs grep rm' 'time grep rm f' 'env LC_ALL=C grep rm f' 'timeout 5 grep rm f' 'sudo ls rm' 'xargs -I{} grep rm {}' \
  "rg -t sh -c 'rm ' src" 'grep -n bash -c rm f' 'git log -S bash -c rm' "echo use sh -c 'rm f'" \
  'nohup ./tail rm x' './scripts/head bash -c "rm -rf build"' 'sudo bin/cat unlink x' 'ls | xargs echo rm | $SHELL' \
  'ls *.bak | xargs -n1 echo rm > c.txt; bash run.sh c.txt' "echo bash -c 'rm x' >> Makefile; make" \
  "echo bash -c 'rm x' | at now" "echo bash -c 'rm x' | crontab -" "echo bash -c 'rm x' | sudo -s" \
  "echo bash -c 'rm x' > a.sh; bash *.sh" "path=(./bin \$path); tail sh -c 'rm x'" "read -r PATH < p; tail sh -c 'rm x'" \
  "builtin . ./env.sh; tail sh -c 'rm x'" "eval \"\$(cat env.sh)\"; tail sh -c 'rm x'" "BASH_ENV=e.sh tail sh -c 'rm x'"; do
  t deny "$c"
done
# T-985: a text that cannot be read (it's) in one part of the line changes nothing for the parts
# behind it: git still knows its folder, and a shell that runs the same text still asks
for c in "printf \"it's done\\n\" | python3 t.py; git checkout a.txt" \
  "printf '%s\\n' \"it's done\" > m.txt && git checkout a.txt && gh pr create -F m.txt" \
  "printf '%s\\n' \"it's done\" | ssh h 'cat > n'; git checkout a.txt"; do
  T_CWD="$GR" t ask "$c"
done
for c in "parallel \"it's\" ::: a; bash -c \"it's\"" "parallel \"it's\" ::: a; ssh h \"it's\"" "parallel \"it's\" ::: a; eval \"it's\"" \
  "parallel \"it's\" ::: a; trap \"it's\" EXIT" "awk \"BEGIN{system(\\\"it's\\\")}\"; bash -c \"it's\""; do
  t ask "$c"
done
# D-800: nor does it hide a delete behind it, in the same command, after a | or a ;
for c in "rk run -- eval \"it's\"; rm x" "rk run -- git -c alias.x=\"a 'b\" x; rm x" "rk run -- git -c alias.x=\"a 'b\" x | xargs rm" \
  "rk run -- eval \"it's\" sh -c 'rm x'" "rk run -- $(printf 'eval %.0s' $(seq 12))ls; rm x"; do
  t deny "$c"; ta deny "$c"
done
t ask "rk run -- eval \"it's\"; ls"; t ask "rk run -- git -c alias.x=\"a 'b\" x; ls"
# D-800: a text that bash cannot read and dash can (sh on Debian): for dash $'\' is a whole word
HD=$'sh <<"E"\necho $\'"\'"\'\\\'"\'"\'; '
for c in 'rm x' 'rm -rf build' 'echo x > pm/ledger.jsonl'; do
  for p in '' 'ssh h ' 'rk run -- '; do
    case "$p" in "ssh h ") c2="ssh h '$HD$c"$'\nE\'';; *) c2="${p}sh -c '$HD$c"$'\nE\'';; esac
    t deny "$c2"; ta deny "$c2"
  done
done
for c in 'git reset --hard' 'git stash drop' 'rk teardown --run'; do
  t ask "sh -c '$HD$c"$'\nE\''; ta deny "sh -c '$HD$c"$'\nE\''
done
t ask $'eval "python3 - <<\'E\'\necho \\$\'\\\\\'; rm x; echo it\'s\nE\n"'  # neither reads it
# the same text twice, first where it does no harm, then in pm/: judged where it is met
for c in "rk run -- sh -c 'echo x > ledger.jsonl'; cd pm; sh -c 'echo x > ledger.jsonl'" \
  "parallel 'tee ledger.jsonl' ::: a; cd pm; bash -c 'tee ledger.jsonl'" \
  "rk run -- sh -c 'echo x > \$f'; for f in pm/ledger.jsonl; do sh -c 'echo x > \$f'; done" \
  "sh -c '$HD""echo x > ledger.jsonl"$'\nE\'; cd pm; '"sh -c '$HD""echo x > ledger.jsonl"$'\nE\''; do
  t deny "$c"; ta deny "$c"
done
for c in 'env - rm f' 'env a.b=1 rm f' 'sudo busybox rm f' 'flock $O grep rm f' 'timeout $O 5 rm f' 'sudo --weird v grep rm f' \
  "echo use sh -c 'rm f' | sh" "rg \$X sh -c 'rm f'" "rg --pre sh -c 'rm f'" "docker exec c sh -c 'rm f'" \
  "find . -exec sh -c 'rm f' \\;" "timeout 5 sh -c 'rm f'" "rg() { sh -c \"\$4\"; }; rg -t sh -c 'rm f'" \
  "alias echo=; echo sh -c 'rm f'" "PATH=/tmp/s:\$PATH; rg -t sh -c 'rm f'" ". ./f; echo sh -c 'rm f'" \
  "echo -delete | xargs find rm" "echo --pre=unlink | xargs rg rm f" "xargs find rm < args.txt"; do
  t deny "$c"
done
# crit8 m1: uv tool takes global options before run, and uv tool uvx is uv tool run
for c in 'uv tool --quiet run rm -rf x' 'uv tool --no-cache run rimraf x' 'uv tool uvx rm -rf x' 'uv tool --quiet uvx rm x'; do
  t deny "$c"; ta deny "$c"
done
t none 'uv tool --quiet list'; t none 'uv tool uvx ruff check .'
# crit8 m2: -- before the verb ends npm / pnpm options; the verb after it is read
for c in "npm -- exec node -e \"require('fs').rmSync('x', {recursive: true})\"" 'pnpm -- exec rm -rf x' 'pnpm -- rimraf x' \
  'yarn -- exec rm x' 'pnpm -- run rimraf x'; do
  t deny "$c"; ta deny "$c"
done
t none 'npm test -- --watch'; t none 'pnpm -- run build'
# DB-212 (crit8 A m3): an option the package manager defines without a value (--silent,
# --verbose, -W, -D) leaves the next word the verb, so an install or remove naming rimraf is
# none; the verb after such a flag is still judged, and a nopt Boolean takes a true / false after it
for c in 'yarn --silent add rimraf' 'pnpm --silent add -D rimraf' 'yarn -W add -D rimraf' 'bun --silent add rimraf' \
  'yarn --verbose remove rimraf' 'npm --silent install rimraf' 'pnpm -D add rimraf' 'bun --verbose remove rimraf'; do
  t none "$c"
done
for c in 'yarn --silent rimraf dist' 'pnpm --silent exec rm x' 'npm --silent exec rm -rf x' 'yarn -W run rimraf x' \
  'bun --verbose x rimraf dist' 'pnpm --silent true exec rm x' 'npm -D false exec rm x' 'yarn --verbose -- exec rm x' \
  'pnpm --silent run rimraf x' 'yarn -W workspace a exec rm x'; do
  t deny "$c"; ta deny "$c"
done
# R15 (D-292): a single test run, rk command or temp-folder script: no decision (normal flow)
for c in 'bash /w/plugins/research-kit/hooks/test-guard-delete.sh' '/bin/bash hooks/test-ledger-guard.sh' 'sh test-x.sh' \
  'python3 -I /w/scenarios/test_scenarios.py' '/usr/bin/python3 -I -B /w/scripts/test_rk.py' \
  'RK_INDEX_DIR=/tmp/s/idx python3 -I /w/scripts/test_rk.py' 'pytest -q tests' 'python3 -m pytest -k x' 'npm test' \
  'python3 -m unittest' 'python3 -I -m unittest discover -s tests 2>&1 | tail -3' \
  'rk list' 'rk add task "x" --desc "y"' 'python3 /tmp/s/probe.py' 'bash /tmp/s/p.sh' 'node /tmp/s/p.js' "sh $S/p.sh"; do
  tm none "$c"
done
# D-546: such a form piped into read-only filters only (grep, head, tail, wc, sort, uniq, cut,
# tr, nl; 2>&1 and |& too) gets no decision either; rows from teammate lines refused in 0.3.x
for c in 'python3 -I /w/scripts/test_snapshot.py 2>&1 | tail -15' 'python3 -I /w/scripts/test_caps.py 2>&1 | tail -8' \
  "python3 -I /tmp/s/crit1_t7oc.py compaction close waste setup 2>&1 | grep -v -E '^\\s*\$' | head -90" \
  'rk supersede -h 2>&1 | head -20' 'rk set T-414 --link T-412 --note "T-412 added to this round" 2>&1 | tail -1' \
  'python3 -I /tmp/s/blind4_probe4.py | tail -17' 'python3 -I /w/scripts/test_guide.py | tail -3' \
  'rk guide team --for codex | wc -c' "python3 -I /w/scripts/test_caps.py | grep -E '^(PASS|FAIL)'" \
  'bash /w/adapters/plugin/hooks/test-guard-delete.sh 2>&1 | tail -5' 'rk show DB-232 | head -30' \
  'python3 -I /w/scripts/test_rk.py 2>&1 | grep FAIL | cut -c1-200 | tail -20' 'rk list |& head -5' \
  'python3 -m pytest -q 2>&1 | tail -3' 'npm test 2>&1 | sort | uniq -c' 'bash /tmp/s/p.sh 2>&1' \
  'rk list | sort -to' \
  'rk list | head' 'python3 x/test_a.py 2>&1'; do  # the last two were deny rows before D-546
  tm none "$c"
done
# T-985: with the redirections of any other line; what follows them is still looked at. [[ as [
for c in 'rk show T-5 2>/dev/null' 'npm test > /tmp/s/log 2>&1' 'rk show T-5 2>/dev/null | head -3' '[[ -f a ]]' \
  '[[ -f a ]] && ls' '[[ a == b ]] || ls' '[ 1 -eq 1 ]' '[[ ! 1 -eq 1 ]]' '[ ! -t 1 ]' '[[ a -nt b ]]'; do
  tm none "$c"
done
for c in 'rk show T-5 > x' "rk show T-5 >> $S/repo/x" 'rk show T-5 2>/dev/null; make' 'rk show T-5 2>/dev/null && make' \
  'rk show T-5 2>/dev/null & make' 'rk show T-5 2>/dev/null | sh' 'rk show T-5 < $f' 'A=1 rk show T-5 2>/dev/null' \
  'rk show T-5 &> /tmp/s/f' '[[ -f a && -f b ]]' '[[ -f $x ]]' '[[ -v x ]]' '[[ -R x ]]' 'read -r x < /tmp/s/f; [[ x -eq 1 ]]' \
  'read -r x < /tmp/s/f; [ x -eq 1 ]' '[[ -f a ]] && make' 'read x < /tmp/s/f; [[ 1 -eq -x ]]' 'read x < /tmp/s/f; [[ -x -eq 1 ]]' \
  'read x < /tmp/s/f; [ 1 -eq -x ]' 'read eq < /tmp/s/f; [[ 1 -eq -eq ]]' '[[ -y a ]]' '[[ a -zz b ]]' '[[ -f a' '[[ ]]'; do
  tm deny "$c"
done
# D-711: rk browser with the teammate's own name; without one it would be the lead's (more
# rows: test_browser.py)
tm none "rk browser open 'https://x.org/?a=1' --who sr1"; tm none 'rk browser tabs --who=sr1 | head'
tm deny 'rk browser tabs'; tm deny 'rk browser tabs --who lead'; t none 'rk browser tabs'
# D-301: a teammate never commits, by rk neither
for c in 'rk commit T-1 --title x' "rk 'commit' T-1 --title x --who sr1" 'rk commit none --title x | head' \
  'RK_X=1 rk commit T-1 --title x' '/usr/local/bin/rk commit T-1 --title x' 'cd /w && rk commit T-1 --title x' \
  'python3 -I /k/scripts/rk.py commit T-1 --title x' 'uv run rk commit T-1 --title x'; do
  ta deny "$c"; t none "$c"
done
# still refused: another operator, a VAR= word before the pipe, a test run after cd, a command
# that is no filter, a filter option that writes, an expansion in a filter
for c in 'rk show D-489; ls /w/pm/worktrees/' 'python3 -I /w/scripts/test_opencode_hook.py | tail -3; sed -n 185,206p /w/x.py' \
  'bash /w/hooks/test-rk-hook.sh; echo "rc=$?"' 'RK_INDEX_DIR=/tmp/s/idx python3 -I /w/scripts/test_rk.py 2>&1 | tail -3' \
  'cd /w && python3 -I test_opencode_hook.py 2>&1 | grep -v "^PASS"' 'python3 -I /w/scripts/test_rk.py 2>&1 | tee /w/log.txt' \
  'rk list | sh' 'python3 -I /w/scripts/test_rk.py | sort -o /w/x' 'rk list | grep $HOME' \
  'python3 -I /w/scripts/test_rk.py > /w/out.txt | tail' 'rk list | head && ls' \
  'rk list | uniq a /w/out' 'rk list | uniq -- a' 'rk list | sort --compress-program=sh' \
  'python3 -m unittest; ls /w/x | sh' 'cd /w && python3 -m unittest' 'python3 -m unittest > /w/log' \
  'python3 -m unittestx' 'python3 -m http.server' \
  'rk list | sort -T /w'; do  # crit1 M1: a filter's write options
  tm deny "$c"
done
# the refusal names where the line left the rule and the way out (D-546)
TAIL="Any line, reads included, also runs sandboxed (macOS, Linux): rk run -- sh -c '<line>' outside a task worktree writes only to temp folders, rk run -C <your task worktree> -- sh -c '<line>' in that worktree too. Network: a temp-folder script as one plain line (the lead reads it first), never rk run. What needs other writes or is refused goes as a plain line with absolute paths in a file: send the path, go on with what does not wait."
LEFT="Hand it to the lead: this line leaves the teammates' read-only list at"
FILT='(only a pipe into cut, egrep, fgrep, grep, head, nl, sort, tail, tr, uniq, wc may follow, and `>` to /dev/null or a temp folder)'
treason() { jq -n --arg c "$1" '{tool_input:{command:$c},agent_id:"x"}' | "$BASH" "$G" | jq -r '.hookSpecificOutput.permissionDecisionReason'; }
for pair in "ls | sh@\`sh\`" "rk show D-1; ls@\`;\` after \`rk\` $FILT" "cd /w && git status@\`git\` after \`cd\` (use git -C <dir>)" \
  "X=1; ls@\`X=1\` (a VAR= word)" "python3 -I /w/test_x.py | tee /w/l@\`tee /w/l\` after \`python3\` $FILT"; do
  reason="$(treason "${pair%%@*}")"
  [ "$reason" = "$LEFT ${pair#*@}. $TAIL" ] || { echo "FAIL teammate deny text: ${pair%%@*}: $reason"; fail=1; }
done
for c in 'rk commit T-1 --title x' 'cd /w && rk commit T-1 --title x'; do
  case "$(treason "$c")" in *"the lead commits"*) ;; *) echo "FAIL teammate commit text: $c: $(treason "$c")"; fail=1;; esac
done
# T-985: a copy is refused for what holds it up: a link, not a write; a folder of 2,500 files
# (a pm folder has more) is looked through
mkdir -p "$S/many" && ( cd "$S/many" && touch $(seq 2500) ); tm none "cp -R $S/many /tmp/s/many"
for pair in "cp -R $S/src /tmp/s/x@$S/src/d/l is a link; cp -RL" "cp f out@a write outside the temp folder" \
  "cd $S; cp -R src /tmp/s/x@needs its full path"; do
  reason="$(treason "${pair%%@*}")"
  case "$reason" in *"${pair#*@}"*) ;; *) echo "FAIL copy deny text: ${pair%%@*}: $reason"; fail=1;; esac
done
# M only in a repo with a ledger (D-293), never for the PowerShell tool
CLAUDE_PROJECT_DIR="$S" tm none 'ls | sh'; CLAUDE_PROJECT_DIR="$S" tm none 'cat f'; tpa none 'Get-ChildItem'
# DB-196: M reads rg, diff, shellcheck and find with the options of the list; options that run a
# program stay refused
for c in 'rg --hidden x src' 'rg --files' 'rg --no-heading -n x .' 'rg --sort path x' 'rg --json x' 'rg --files --hidden -g "*.py"' \
  'diff --side-by-side a b' 'shellcheck --norc f.sh' 'find . -perm 644 -name x' 'find . -name x -ls'; do
  tm none "$c"
done
for c in 'rg --pre-glob "*.gz" --pre cat x' 'rg --search-zip x' 'rg --hostname-bin x .' 'rg --no-hidden-frob x'; do
  tm deny "$c"
done
# DB-177: the round-2 holes; the proof refuses each line (M denies; it never allows: D-309)
# crit2 R2-B1: an unquoted # that starts a word is a comment, so a #' or #$' there opens no quote;
# a # inside a word (after \;) is none
for c in $'read -r v < /tmp/s/p #\'\necho "${a[v]}" #\'' $'read -r v < /tmp/s/p #\'\necho ${(e)v} #\'' \
  $'ls # $\'\necho "${a[v]}" # \'' $'echo \\;#\'\n\' "${a[v]}"' $'ls;#\'\necho ${(e)v}'; do
  tm deny "$c"
done
tm none "echo 'a#b' x#y # it's a comment"; tm none $'ls # don\'t\nwc -l f'
# crit2 R2-B2: cp -R src/ dest/ copies src's contents into dest, where a link may wait
tm deny "cp -R $S/src2/ $S/t/"; tm deny "cp -r $S/src2/ $S/t"; tm none "cp -R $S/src2 /tmp/s/r2b2"
# crit2 R2-m1: the last of -H / -L counts; no relative cp -R source in a line with cd
tm deny "cp -RLH $S/src /tmp/s/y"; tm deny "cp -LRH $S/src /tmp/s/y"; tm none "cp -RHL $S/src /tmp/s/y"
tm deny "cd $S; cp -R src /tmp/s/y"; tm deny "cd $S && cp -R src2 /tmp/s/y"; tm none "cd $S && cp -R $S/src2 /tmp/s/y"
# blind10 B1 / B2: zsh ties path, fpath, cdpath, ... to PATH, FPATH, CDPATH; zsh reads -t, -n, -p
# without bash's value, so that word is a name
for c in 'for path in /tmp/s/bin; do ls; done' 'read path < /tmp/s/p; ls' 'echo /tmp/s/bin | read path; ls' \
  'for fpath in /tmp/s; do ls; done' 'for cdpath in /tmp/s; do cd bin; done' 'for argv in a; do ls; done' \
  'read -t PATH < /tmp/s/p; ls' 'read -n PATH < /tmp/s/p' 'read -p path x < /tmp/s/p' 'read -tPATH < /tmp/s/p' \
  'read -a path < /tmp/s/p' 'read -r options < /tmp/s/p'; do
  tm deny "$c"
done
for c in 'for file in *.md; do wc -l "$file"; done' 'for d in a b; do ls "$d"; done' 'read -t 5 x < /tmp/s/p' \
  'read -r -n 1 key < /tmp/s/p' 'while read -r line; do echo "$line"; done < f'; do
  tm none "$c"
done
# DB-212 (crit8 A m4): common loop names (no zsh special parameter, with every module loaded)
# and a bash read -p prompt that is no name in zsh (zsh reads -p without a value: an
# identifier there stays a name, as path above)
for c in 'for test in a b; do ls $test; done' 'for repo in a b; do ls "$repo"; done' 'read -p "name: " x < /tmp/s/p' \
  'for branch in a b; do echo $branch; done' 'read -rp "dir? " d < /tmp/s/p' 'for entry in *; do wc -l "$entry"; done'; do
  tm none "$c"
done
for c in 'read -p "a[1]" x < /tmp/s/p' 'read -p PATH x < /tmp/s/p' 'read -p "path[1] x" < /tmp/s/p' 'for status in a; do ls; done' \
  'for prompt in a; do ls; done' 'for options in a; do ls; done' 'read -p "x: " PATH < /tmp/s/p' 'read -p "PATH?x: " < /tmp/s/p' \
  'read -p "path[1]?x: " < /tmp/s/p'; do
  tm deny "$c"
done
# DB-218, D-399: a pane teammate's input has agent_type and no agent_id (as a lead started
# with --agent); its Claude Code process (CLAUDE_PID, counted while CLAUDE_CODE_SESSION_ID is
# the input's session_id) was started with --team-name. It gets the subagent rules: the waste
# helper, an ask and M are denied. The --agent lead and another session's pid get the lead's.
TP="$(fake --team-name t --agent-id m@t --agent-type general-purpose)"
LP="$(fake --agent general-purpose)"
pane() { # pane <CLAUDE_PID> <env session id> <command> [reason]: the decision (none for
  # none), or with a 4th argument its reason
  local got
  got="$(jq -n --arg c "$3" --arg d "$CLAUDE_PROJECT_DIR" \
    '{tool_input:{command:$c},cwd:$d,agent_type:"general-purpose",session_id:"s-pane"}' |
    env CLAUDE_PID="$1" CLAUDE_CODE_SESSION_ID="$2" "$BASH" "$G" |
    jq -r ".hookSpecificOutput.permissionDecision${4:+Reason} // empty")"
  [ -n "${4:-}" ] || got="${got:-none}"
  printf '%s\n' "$got"
}
for c in "bash $W sr1 t f" "echo 'unclosed" 'sudo --weird v git branch -d b' 'touch notes.md'; do
  [ "$(pane "$TP" s-pane "$c")" = deny ] || { echo "FAIL pane teammate not denied: $c"; fail=1; }
  want="$(pane "" "" "$c")"
  [ "$want" != deny ] || { echo "FAIL lead denied: $c"; fail=1; }
  [ "$(pane "$LP" s-pane "$c")" = "$want" ] || { echo "FAIL --agent lead not as the lead: $c"; fail=1; }
  [ "$(pane "$TP" s-other "$c")" = "$want" ] || { echo "FAIL another session's pid counted: $c"; fail=1; }
done
case "$(pane "$TP" s-pane "bash $W sr1 t f" reason)" in
  *"Lead:"*|"") echo "FAIL pane teammate waste reason text"; fail=1;; esac
# a ps that needs a second is waited for
if [ -n "$X" ]; then
  echo "left out: a ps of 1 s (rk starts none on Windows)"
else
PL="$(mktemp -d)"; printf '#!/bin/sh\nsleep 1\nexec "%s" "$@"\n' "$(command -v ps)" > "$PL/ps"; chmod +x "$PL/ps"
[ "$(PATH="$PL:$PATH" pane "$TP" s-pane 'touch notes.md')" = deny ] || { echo "FAIL a ps of 1 s: pane teammate not denied"; fail=1; }
fi
unfake "$TP" "$LP"
# DB-197: a hook started with an open stdin that sends nothing returns in time (no decision)
s0=$SECONDS; out="$(REAL_LIMITS=1 "$BASH" "$G" < <(sleep $((9 + 2 * LATE))))"
[ $((SECONDS - s0)) -le $((6 + LATE)) ] && [ -z "$out" ] || { echo "FAIL silent open stdin: $((SECONDS - s0)) s, out=$out"; fail=1; }
# crit8 B1: once a byte has come, a pause past STDIN_WAIT does not end the read (the old hook
# waited too): input sent in two parts 3 s apart still gets its verdict. The hook starts
# once the first part is there
in="$(jq -n '{tool_input:{command:"rm -rf x"}}')"
got="$({ printf '%s' "${in:0:20}"; : > "$TOP/first"; sleep 3; printf '%s' "${in:20}"; } |
  { until [ -e "$TOP/first" ]; do sleep 0.1; done; REAL_LIMITS=1 "$BASH" "$G"; } | jq -r '.hookSpecificOutput.permissionDecision // empty')"
[ "$got" = deny ] || { echo "FAIL input with a 3 s pause: got=${got:-none}"; fail=1; }
# 0.3.2 (arch4 I5, R6): rk hook pre-tool picks the guard by tool_name. Bash, PowerShell or
# none named: the delete guard; another tool: no output; a deny is JSON with exit 0
for c in '{"tool_name":"Bash","tool_input":{"command":"rm x"}}' '{"tool_input":{"command":"rm x"}}'; do
  out="$(printf '%s' "$c" | "$BASH" "$G")"
  case "$out" in *'"permissionDecision": "deny"'*) ;; *) echo "FAIL i5 no deny for $c: $out"; fail=1;; esac
done
out="$(printf '%s' '{"tool_name":"Read","tool_input":{"command":"rm x","file_path":"pm/ledger.jsonl"}}' | "$RK_HOOK_BIN" hook pre-tool)"; rc=$?
[ "$rc" = 0 ] && [ -z "$out" ] || { echo "FAIL i5 another tool: exit $rc, output: $out"; fail=1; }
out="$(printf '%s' 'not json' | "$RK_HOOK_BIN" hook pre-tool)"; rc=$?
[ "$rc" = 0 ] && [ -z "$out" ] || { echo "FAIL i5 unparsable input: exit $rc, output: $out"; fail=1; }
printf '%s' '{"tool_input":{"command":"rm x"}}' | "$RK_HOOK_BIN" hook pre-tool >/dev/null
[ $? = 0 ] || { echo "FAIL r6 rk hook exits non-zero on a deny"; fail=1; }

# dry runs delete nothing, the forms beside them do; a copy into pm/ can land on the ledger
# (all forms: test_rk.py, test_guard_passes_a_dry_run and test_guard_sees_a_copy_...)
t none 'git clean -n'
t none 'git clean -nfd'
t none 'git clean -fdn'
t none 'git rm --cached big.bin'
t none 'git worktree prune -n'
t none 'rsync -an --delete a/ b/'
t none 'git stash drop --help'
t deny 'git clean -fde n'
t deny 'git clean -f -e -n'
t deny 'git clean -n --no-dry-run -f'
t deny 'rsync -a --delete --exclude -n a/ b/'
t deny 'echo --no-dry-run | xargs git clean -fn'
tm deny 'git clean -n'
tm deny 'git rm --cached big.bin'
t deny 'cp /tmp/ledger.jsonl pm/'
t deny 'cp -t pm /tmp/ledger.jsonl'
t deny 'curl -o pm/ledger.jsonl http://x'
t none 'cp /tmp/config.json pm/'
t none 'cp pm/ledger.jsonl /tmp/copy/'
t none 'git commit -m "Add cp, rm and mv helpers"'

# T-650: small faults, what passes and beside it what deletes (all forms: test_rk.py,
# test_guard_small_faults and the tests after it)
t deny 'fd -e tmp -x rm'
t deny "trap 'rm -rf build' EXIT"
t deny 'poetry run rm f'
t none 'poetry run pytest'
t deny $'python3 - <<\'EOF\'\nfrom os import remove as rm\nrm(1)\nEOF'
t deny "grep rm x.sh | python3 -c 'exec(input())'"
t deny $'((cat<<1))\n"\n1\nrm f #"'
t deny $'cat > notes.md <<\'EOF\'\nall:\n\trm f\nEOF\n(make -f -) < notes.md'
t none "sh -c 'cat x &>/dev/null'"
t deny "sh -c 'cat x &>/dev/null rm y'"
t deny "bash -c 'cat x &>/dev/null rm y'"
t none "perl -Mstrict -ne 'print' pm/ledger.jsonl"
t deny "perl -Mstrict -i -pe 1 pm/ledger.jsonl"
t deny "perl '-w -i' -pe 1 pm/ledger.jsonl"
t ask "cat > d.json <<'EOF'
a clean run $big
EOF"
ta deny "echo a clean run $big"
t deny "git clean -fd; echo $big"

# umlauts and emoji through jq, the launcher and the process alike
both t deny 'rm "Müller 🗑.txt"'; both t none 'echo "Grüße 🎉"'; both ta deny 'rm "Ärger ✓.md"'

asked=0 chained=0
while read -r m; do asked=$((asked + 1)); [ "$m" = i ] || chained=$((chained + 1)); done < "$TOP/rows"
echo "$asked rows asked, $chained of them through the chain"
[ "$asked" -ge "$HOLDS" ] || { echo "FAIL only $asked of $HOLDS rows were asked"; fail=1; }
[ -s "$HUNG" ] && echo "note: $(($(wc -c <"$HUNG"))) waits ran out, though ten times as long (test-patient.py)"
[ "$fail" = 0 ] && green=1 && echo "guard tests ok"
exit "$fail"
