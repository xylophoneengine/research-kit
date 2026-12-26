#!/bin/bash
# Self-check for the hook launcher rk-hook.sh (D-421, 0.3.2 W1): which rk it runs, how it
# hands rk the input, and what it does when rk is missing, too old (exit 2 on `hook`) or
# crashes: exit 0, a notice the user sees, and its own refusals for pre-tool (B1, N1, N3,
# D-537). Fake rks only; the hook rules themselves are pinned by test-guard-delete.sh,
# test-ledger-guard.sh, test-handoff-hook.sh and test-recall-hook.sh through this launcher.
# /bin/bash <suite> tests the launcher under bash 3.2. Prints FAIL lines, exits 1 on any.
# DB-297: every temp folder of this suite lies in $TOP. A green run removes exactly that folder,
# any other keeps it and prints its path. (macOS's mktemp -d ignores TMPDIR: name the place.)
# HOOKS, SCRIPTS, PLUGIN: the code under test; X, native, unixy, runnable: what differs
# on Windows (test_stand_in.py)
SH="$(python3 -I "$(dirname "$0")/../test_stand_in.py" sh)" && eval "$SH" || exit 1
TOP="$(mktemp -d)" && TOP="$(native "$TOP")" || exit 1
readonly TOP; green=""
trap 'if [ -n "$green" ]; then rm -rf -- "$TOP"; else echo "test folder kept: $TOP"; fi' EXIT
mktemp() { command mktemp "$@" "$TOP/tmp.XXXXXXXXXX"; }
L="$HOOKS/rk-hook.sh"
fail=0
exec </dev/null
unset CLAUDE_CODE_SESSION_ID RK_SESSION_ID CODEX_THREAD_ID OPENCODE_SESSION_ID VIBE_SESSION RK_VIBE_PID RK_HARNESS RK_HOOK_BIN RK_BIN CLAUDE_PROJECT_DIR
export HOME="$(mktemp -d)" XDG_CACHE_HOME="$(mktemp -d)" CLAUDE_PLUGIN_ROOT=/PLUG
NORKPATH=""; oifs=$IFS; IFS=:
for d in $PATH; do [ -x "$d/rk" ] || [ -x "$d/rk.exe" ] || NORKPATH="${NORKPATH:+$NORKPATH:}$d"; done; IFS=$oifs
export PATH="$NORKPATH"
has() { case "$3" in *"$2"*) ;; *) echo "FAIL $1 lacks: $2"; fail=1;; esac; }
lacks() { case "$3" in *"$2"*) echo "FAIL $1 has: $2"; fail=1;; esac; }
is() { [ "$2" = "$3" ] || { echo "FAIL $1: got [$3], want [$2]"; fail=1; }; }
json() { printf '%s' "$2" | jq -e . >/dev/null 2>&1 || { echo "FAIL $1 is not JSON: $2"; fail=1; }; }
# D-555: the notice names both ways out, the turn-off in each harness's own words (the CLIs'
# own commands (claude plugin disable, codex plugin remove) or the plugin link of opencode and Vibe)
way() {
  case "$1" in
    codex) printf '%s' 'run "codex plugin remove research-kit@research-kit"';;
    opencode) printf '%s' 'delete the link ~/.config/opencode/plugins/research-kit.js and run "opencode service restart"';;
    vibe) printf '%s' 'delete the link ~/.vibe/plugins/research-kit and start a new session';;
    *) printf '%s' 'run "claude plugin disable research-kit@research-kit" (or turn it off in /plugin)';;
  esac
}
i7() { # i7 <harness>: the notice with rk missing
  printf '%s' '[research-kit] rk is not installed: ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address), then start a new session. Or, if the user would rather go without rk, they turn research-kit off: '"$(way "$1")"'. Until then team briefs are refused and the start block and decision pointers are off.'
}
I7="$(i7 claude-code)"; I7C="$(i7 codex)"; I7O="$(i7 opencode)"; I7V="$(i7 vibe)"
ASK='Tell the user this, kindly, at the start of your reply and before anything else, and again in every reply until they have installed rk or turned research-kit off.'
OFF='Also off until then: every edit and every shell command but a plain read (ls, cat, grep, git log and the like), the compaction handoff lines and the kit notice.'

# fake rks: ok records its argv and input and answers; old has no `hook` (argparse: exit 2);
# crash writes half a JSON object, then dies
F="$(mktemp -d)"
mk() { printf '#!/bin/sh\n%s\n' "$2" > "$F/$1"; chmod +x "$F/$1"; }
mk ok 'printf "%s\n" "$*" > "$0.argv"; /bin/cat > "$0.in"; echo "ok $*"'
mk other '/bin/cat >/dev/null; echo "other $*"'
mk old 'exit 2   # argparse: "invalid choice: hook" on stderr'
mk crash 'printf "{\"hookSpecificOutput\": {\"permissionDecision\": "; exit 1'
printf 'echo not run\n' > "$F/noexec"   # a file that is not executable
mkdir -p "$F/dir"

# ---- which rk runs the hook (N1): the first executable file of RK_HOOK_BIN, RK_BIN, PATH,
# ~/.local/bin; rk.exe on Windows
P1="$(unixy "$(mktemp -d)")"; cp "$F/other" "$P1/rk$X"
out="$(RK_HOOK_BIN="$F/ok" RK_BIN="$F/other" PATH="$P1:$PATH" bash "$L" start)"; is order-hookbin "ok hook start" "$out"
out="$(RK_BIN="$F/ok" PATH="$P1:$PATH" bash "$L" prompt)"; is order-rkbin "ok hook prompt" "$out"
out="$(PATH="$P1:$PATH" bash "$L" prompt)"; is order-path "other hook prompt" "$out"
mkdir -p "$HOME/.local/bin"; cp "$F/ok" "$HOME/.local/bin/rk$X"
out="$(bash "$L" pre-compact)"; is order-localbin "ok hook pre-compact" "$out"
out="$(PATH="$P1:$PATH" bash "$L" pre-compact)"; is order-path-first "other hook pre-compact" "$out"
# a non-executable RK_HOOK_BIN or RK_BIN, or a folder, counts as missing: the next one runs
out="$(RK_HOOK_BIN="$F/noexec" RK_BIN="$F/dir" bash "$L" start)"; is order-noexec "ok hook start" "$out"
rm -f "$HOME/.local/bin/rk$X"
out="$(RK_BIN="$F/noexec" bash "$L" prompt)"; is noexec-missing "$I7" "$(printf '%s' "$out" | jq -r .systemMessage)"
# an empty PATH entry is not the current folder: an rk there never runs
out="$(cd "$P1" && PATH=":$PATH:" bash "$L" prompt)"; has empty-entry "rk is not installed" "$out"
# Windows (OSTYPE msys or cygwin): rk.exe, never a plain rk
# (rk first: Git's cp takes "rk" for a "rk.exe" that is there)
W="$(unixy "$(mktemp -d)")"; cp "$F/other" "$W/rk"; cp "$F/ok" "$W/rk.exe"
for o in msys cygwin; do
  out="$(OSTYPE=$o PATH="$W:$PATH" bash "$L" start)"; is "win-$o" "ok hook start" "$out"
done
out="$(OSTYPE=darwin23 PATH="$W:$PATH" bash "$L" start)"; is win-posix "other hook start" "$out"

# ---- the harness (D-426, arch4 R5): claude-code when RK_HARNESS is unset or empty; a
# user's own value wins
mk harn '/bin/cat >/dev/null; echo "harness=$RK_HARNESS"'
out="$(unset RK_HARNESS; RK_BIN="$F/harn" bash "$L" start)"; is harness-unset "harness=claude-code" "$out"
out="$(RK_HARNESS= RK_BIN="$F/harn" bash "$L" start)"; is harness-empty "harness=claude-code" "$out"
out="$(RK_HARNESS=other RK_BIN="$F/harn" bash "$L" start)"; is harness-own "harness=other" "$out"

# ---- the input, read once (N3) and handed to rk whole
in='{"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "echo \"a\\b\" | tr a b"}}'
out="$(printf '%s' "$in" | RK_BIN="$F/ok" bash "$L" pre-tool)"; is pass-out "ok hook pre-tool" "$out"
is pass-argv "hook pre-tool" "$(cat "$F/ok.argv")"; is pass-in "$in" "$(cat "$F/ok.in")"
# a paused input is read to its end (crit8 B1); the launcher starts once the first part is there
{ printf '%s' "${in:0:20}"; : > "$TOP/first"; sleep 3; printf '%s' "${in:20}"; } |
  { until [ -e "$TOP/first" ]; do sleep 0.1; done; RK_BIN="$F/ok" bash "$L" pre-tool; } >/dev/null
is paused-in "$in" "$(cat "$F/ok.in")"
# a big input (200 kB) whole
big="{\"prompt\": \"$(printf '%0200000d' 0)\"}"
printf '%s' "$big" | RK_BIN="$F/ok" bash "$L" prompt >/dev/null; is big-in "$big" "$(cat "$F/ok.in")"
# a stdin that stays open and sends nothing: rk runs with an empty input within ~2 s (DB-197)
# (20: far from the 2 s, for a slow machine, and from the 30 without them)
s0=$SECONDS; out="$(RK_BIN="$F/ok" bash "$L" start < <(exec sleep 30 2>/dev/null))"
[ $((SECONDS - s0)) -le 20 ] || { echo "FAIL silent stdin took $((SECONDS - s0)) s"; fail=1; }
is silent-out "ok hook start" "$out"; is silent-in "" "$(cat "$F/ok.in")"
# no cat on PATH: the builtin read takes the whole input
E="$(mktemp -d)"
out="$(printf '%s' "$in" | RK_BIN="$F/ok" PATH="$E" /bin/bash "$L" pre-tool)"; is nocat-in "$in" "$(cat "$F/ok.in")"

# ---- rk missing, old or crashed: for each event exit 0, a notice the user sees, never a
# half-written JSON from rk (B1)
for k in missing old crash; do
  case $k in
    missing) b=""; n="$I7";;
    old) b="$F/old"; n="[research-kit] rk at $F/old failed on its hook entry (rk hook EVENT, exit 2): it is older than this plugin, or broken.";;
    crash) b="$F/crash"; n="[research-kit] rk at $F/crash failed on its hook entry (rk hook EVENT, exit 1): it is older than this plugin, or broken.";;
  esac
  for ev in start pre-compact post-compact prompt pre-tool bogus ''; do
    out="$(RK_BIN="$b" bash "$L" $ev <<<'{"tool_name": "Bash", "tool_input": {"command": "ls"}}')"; rc=$?
    t="$k-${ev:-none}"; ne="${n//EVENT/${ev:-<none>}}"
    is "$t-exit" 0 "$rc"; lacks "$t" "permissionDecision\": " "$out"
    case "$ev" in
      start) json "$t" "$out"
        has "$t-message" "$ne" "$(printf '%s' "$out" | jq -r .systemMessage)"
        has "$t-message" "$OFF" "$(printf '%s' "$out" | jq -r .systemMessage)"
        has "$t-context" "$OFF" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
        has "$t-context" "$ne" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
        has "$t-context" "$ASK" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
        is "$t-event" SessionStart "$(printf '%s' "$out" | jq -r .hookSpecificOutput.hookEventName)";;
      prompt) json "$t" "$out"   # D-555: the user sees the notice, the model is told to pass it on
        has "$t-message" "$ne" "$(printf '%s' "$out" | jq -r .systemMessage)"
        has "$t-context" "$ne" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
        has "$t-context" "$ASK" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
        is "$t-event" UserPromptSubmit "$(printf '%s' "$out" | jq -r .hookSpecificOutput.hookEventName)";;
      post-compact) has "$t" "[surviving-compaction]" "$out"; has "$t" "$ne" "$out"; lacks "$t" "systemMessage" "$out";;
      pre-compact) has "$t" "$ne" "$out"; lacks "$t" "Instructions for this summary" "$out";;
      pre-tool) is "$t" "" "$out";;   # ls passes: no decision, no notice per tool call
      *) json "$t" "$out"; has "$t" "$ne" "$(printf '%s' "$out" | jq -r .systemMessage)";;
    esac
  done
done

# ---- Codex reads stdout that starts with [ or { as JSON: the launcher's own plain text
# starts with "# " there (T8 live run); under Claude Code it is unchanged
for ev in post-compact pre-compact; do
  out="$(RK_HARNESS=codex RK_BIN="" bash "$L" $ev <<<'{}')"
  case "$out" in "# ["*) ;; *) echo "FAIL codex-$ev does not start with '# [': $out"; fail=1;; esac
  out="$(RK_HARNESS=claude-code RK_BIN="" bash "$L" $ev <<<'{}')"
  case "$out" in "["*) ;; *) echo "FAIL claude-code-$ev does not start with '[': $out"; fail=1;; esac
done
has codex-post-compact "# [surviving-compaction] Context was just compacted and rk does not run" "$(RK_HARNESS=codex RK_BIN="" bash "$L" post-compact <<<'{}')"

# ---- pre-tool without a working rk (D-537): every edit and every shell line is denied, but
# a plain read (no ; & | < > ` $ ( ) or line break, first word ls cat head tail grep rg wc pwd
# which, or git status|log|diff|show) and the install line; a team brief where a ledger is;
# read tools and every other call pass
R="$(mktemp -d)"; mkdir -p "$R/pm" "$R/sub"; : > "$R/pm/ledger.jsonl"
N="$(mktemp -d)"   # no ledger
dec() { # dec <want> <label> <hook input>: the decision of the launcher with rk missing / old
  local b got
  for b in "" "$F/old" "$F/crash"; do
    got="$(RK_BIN="$b" "$BASH" "$L" pre-tool <<<"$3")"; [ $? = 0 ] || { echo "FAIL $2 exit not 0"; fail=1; }
    if [ -z "$got" ]; then got=none; else
      json "$2" "$got"; got="$(printf '%s' "$got" | jq -r '.hookSpecificOutput.permissionDecision // "none"')"
    fi
    is "$2 (rk ${b:-missing})" "$1" "$got"
  done
}
bash_in() { jq -n --arg c "$1" '{tool_name: "Bash", tool_input: {command: $c}}'; }
ADDR=git+https://github.com/xylophoneengine/research-kit
for c in 'ls -la' 'cat a.txt' 'grep -rn "rm" src' "grep -n 'sed -i' pm/ledger.jsonl" "grep 'a\\.b' f" \
  'rg -n tee pm/ledger.jsonl' 'head -1 pm/STATUS.md' 'tail -n 3 pm/ledger.jsonl' 'wc -l pm/ledger.jsonl' 'pwd' 'which rk' \
  'git status' 'git log --oneline -3' 'git log --grep=cp -- pm/ledger.jsonl' 'git diff pm/ledger.jsonl' 'git show HEAD:pm/ledger.jsonl' \
  'ls *.md' 'cat {a,b}.txt' 'cat Müller.txt' '  ls  -l  ' "uv tool install $ADDR" " uv  tool install $ADDR " \
  "pipx install $ADDR" 'uv tool upgrade research-kit'; do
  CLAUDE_PROJECT_DIR="$R" dec none "pass: $c" "$(bash_in "$c")"
done
for c in 'rm -rf x' 'echo x' 'ls; rm x' 'ls && rm x' 'ls || rm x' 'ls | sh' 'ls & rm x' 'cat x > y' \
  'cat x >> pm/ledger.jsonl' 'cat < x' 'echo $(id)' 'ls `id`' 'ls $HOME' '(ls)' $'ls\nrm x' $'ls\rrm x' $'ls\t-l' \
  'git commit -m x' 'git add pm/ledger.jsonl' 'git -C d status' 'git stash' 'git worktree remove ../w' \
  'git diff --output=x' 'git log --outp=x' 'git diff --ext-diff' 'rg --pre sh x .' 'rg --pre=sh x' '/bin/cat f' \
  'A=1 cat f' 'sudo cat f' 'python3 -c "print(1)"' 'sed -n 1p f' 'cp a b' 'rk list' '' "uv tool install $ADDR --force" \
  'uv tool install research-kit' 'git grep -n x'; do
  CLAUDE_PROJECT_DIR="$N" dec deny "deny: $c" "$(bash_in "$c")"
done
# crit1 B1: on an rg or git line a quote, backslash, brace or glob could change the words the
# shell hands over, so none passes; rg --hostname-bin runs a program too
for c in "rg '--pre' rm x ." "rg --pr''e rm x ." 'rg "--pre" rm x .' 'rg --pr\e rm x .' 'rg {--pre,rm} x .' \
  "git log '--output=/tmp/x' -1" 'git log {--output=/tmp/x,-1}' "git diff '--ext-diff'" \
  'rg --hostname-bin=/bin/sh --hyperlink-format=default x .' 'rg --hostname-bin /bin/sh x .' 'rg -n x src/*.py' \
  'git log -- s?c' 'git show HEAD:[a]' 'git diff --outp\ut=x'; do
  CLAUDE_PROJECT_DIR="$N" dec deny "deny (B1): $c" "$(bash_in "$c")"
done
for c in 'rg -n --hidden tee pm' 'rg -l x src' 'git log --oneline -5 -- src' 'git diff HEAD~2 --stat' 'git show --stat HEAD'; do
  CLAUDE_PROJECT_DIR="$N" dec none "pass (B1): $c" "$(bash_in "$c")"
done
# the command field: a JSON escape that may stand for a control or a metacharacter, a value
# that is no string (DB-247) and a second "command" key are refused; a non-ASCII \u passes
dec deny "escaped semicolon" '{"tool_name": "Bash", "tool_input": {"command": "ls \u003b rm x"}}'
dec deny "escaped control" '{"tool_name": "Bash", "tool_input": {"command": "ls \u0015rm x"}}'
dec none "non-ASCII escape" '{"tool_name": "Bash", "tool_input": {"command": "cat M\u00fcller.txt"}}'
dec none "escaped backslash" '{"tool_name": "Bash", "tool_input": {"command": "grep a\\\\.b f"}}'
dec deny "list-shaped command" '{"tool_name": "Bash", "tool_input": {"command": ["ls"]}}'
dec deny "a second command key" '{"tool_name": "Bash", "tool_input": {"command": ["rm", "x"], "x": {"command": "ls"}}}'
dec deny "no command" '{"tool_name": "Bash", "tool_input": {}}'
dec deny "no tool_name: a shell command (0.3.1 rows)" '{"tool_input": {"command": "rm -rf x"}}'
dec none "no tool_name, a plain read" '{"tool_input": {"command": "ls"}}'
dec deny "PowerShell Remove-Item" "$(jq -n '{tool_name: "PowerShell", tool_input: {command: "Remove-Item -Recurse x"}}')"
dec none "PowerShell ls" "$(jq -n '{tool_name: "PowerShell", tool_input: {command: "ls"}}')"
dec deny "subagent rm" "$(jq -n '{tool_name: "Bash", agent_id: "a1", tool_input: {command: "rm x"}}')"
dec none "subagent ls" "$(jq -n '{tool_name: "Bash", agent_id: "a1", tool_input: {command: "ls"}}')"
# one reason: what passes, then the notice with the install line
NW='rk does not run, so this hook refuses every edit and every shell command but a plain read (one command: ls, cat, head, tail, grep, rg, wc, pwd, which, or git status, log, diff or show; no ; & | < > ` $ ( ) or line break) and the rk install or upgrade line, which the user runs.'
r="$(bash "$L" pre-tool <<<"$(bash_in 'rm f')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
is shell-reason "$NW $I7" "$r"
r="$(RK_BIN="$F/old" bash "$L" pre-tool <<<"$(bash_in 'rm f')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has old-shell-reason "$NW [research-kit] rk at $F/old failed on its hook entry (rk hook pre-tool, exit 2)" "$r"
has old-shell-reason 'Ask the user to run "uv tool upgrade research-kit"' "$r"
# every edit: Edit, Write, MultiEdit, with a ledger or without, any file
ed() { jq -n --arg t "$1" --arg p "$2" '{tool_name: $t, tool_input: {file_path: $p}}'; }
for t in Edit Write MultiEdit; do
  for p in "$R/pm/ledger.jsonl" "$R/README.md" 'C:\\r\\PM\\Ledger.jsonl'; do
    CLAUDE_PROJECT_DIR="$R" dec deny "$t $p" "$(ed "$t" "$p")"
    CLAUDE_PROJECT_DIR="$N" dec deny "$t $p, no ledger" "$(ed "$t" "$p")"
  done
done
r="$(CLAUDE_PROJECT_DIR="$N" bash "$L" pre-tool <<<"$(ed Write "$N/a.txt")" | jq -r .hookSpecificOutput.permissionDecisionReason)"
is edit-reason "$NW $I7" "$r"
# a team brief: denied only where a ledger is (the project folder, a parent up to its git top
# level, or a linked worktree's main checkout), never from a subagent
brief() { jq -n --arg t "$1" '{tool_name: $t, tool_input: {prompt: "DELIVERABLE: x\nTASK: T-1", message: "DELIVERABLE: x"}}'; }
for t in Agent SendMessage; do
  CLAUDE_PROJECT_DIR="$R" dec deny "$t brief" "$(brief "$t")"
  CLAUDE_PROJECT_DIR="$R/sub" dec deny "$t brief from a subfolder" "$(brief "$t")"
  CLAUDE_PROJECT_DIR="$N" dec none "$t brief, no ledger" "$(brief "$t")"
  CLAUDE_PROJECT_DIR="$R" dec none "$t brief, subagent" "$(brief "$t" | jq '. + {agent_id: "a1"}')"
  CLAUDE_PROJECT_DIR="$R" dec none "$t, no brief" "$(jq -n --arg t "$t" '{tool_name: $t, tool_input: {prompt: "look up X"}}')"
done
dec deny "brief, ledger from the cwd field" "$(brief Agent | jq --arg c "$R" '. + {cwd: $c}')"
M="$(mktemp -d)"; WT="$(mktemp -d)"; mkdir -p "$M/pm" "$M/.git/worktrees/wt"; : > "$M/pm/ledger.jsonl"
printf 'gitdir: %s/.git/worktrees/wt\n' "$M" > "$WT/.git"
CLAUDE_PROJECT_DIR="$WT" dec deny "brief in a linked worktree" "$(brief Agent)"
# weekly files that lost pm/ledger.jsonl are a ledger all the same
rm "$M/pm/ledger.jsonl"; mkdir -p "$M/pm/ledger/2026"; : > "$M/pm/ledger/2026/12-W52-ledger.jsonl"
for d in "$M" "$WT"; do
  CLAUDE_PROJECT_DIR="$d" dec deny "brief, pm/ledger.jsonl lost, $d" "$(brief Agent)"
done
r="$(CLAUDE_PROJECT_DIR="$R" "$BASH" "$L" pre-tool <<<"$(brief Agent)" | jq -r .hookSpecificOutput.permissionDecisionReason)"
is brief-reason "A team brief is checked by rk brief-check. $I7" "$r"
# read tools and any other tool: no output, whatever their input holds
for t in Read Grep Glob AskUserQuestion WebFetch; do
  CLAUDE_PROJECT_DIR="$R" dec none "$t" "$(jq -n --arg t "$t" '{tool_name: $t, tool_input: {command: "rm -rf x", file_path: "pm/ledger.jsonl", questions: []}}')"
done
# under Codex: apply_patch is an edit; a spawn or follow-up is a brief where a ledger is; the
# project folder is the stdin cwd only
patch_in() { jq -n --arg c "$1" --arg w "$2" '{tool_name: "apply_patch", cwd: $w, tool_input: {command: $c}}'; }
team_in() { jq -n --arg t "$1" --arg k "$2" --arg w "$3" '{tool_name: $t, cwd: $w, tool_input: {($k): "t_1_jr1", message: "gAAAAABopaque"}}'; }
RK_HARNESS=codex dec deny "codex patch add" "$(patch_in $'*** Begin Patch\n*** Add File: a.txt\n+x\n*** End Patch' "$N")"
RK_HARNESS=codex dec deny "codex patch ledger" "$(patch_in $'*** Begin Patch\n*** Update File: pm/ledger.jsonl\n*** End Patch' "$R")"
RK_HARNESS=codex dec deny "codex shell rm" "$(bash_in 'rm f')"
RK_HARNESS=codex dec deny "codex shell apply_patch" "$(bash_in $'apply_patch <<\'EOF\'\n*** Begin Patch\n*** Add File: a.txt\n*** End Patch\nEOF')"
RK_HARNESS=codex dec deny "codex worktree remove" "$(bash_in 'git worktree remove ../w')"
RK_HARNESS=codex dec none "codex shell git log" "$(bash_in 'git log -3')"
r="$(RK_HARNESS=codex "$BASH" "$L" pre-tool <<<"$(bash_in 'rm f')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
is codex-reason "$NW $I7C" "$r"
for t in "collaborationspawn_agent task_name" "collaborationfollowup_task target"; do
  set -- $t
  RK_HARNESS=codex dec deny "codex $1" "$(team_in "$1" "$2" "$R")"
  RK_HARNESS=codex dec none "codex $1, no ledger" "$(team_in "$1" "$2" "$N")"
done
RK_HARNESS=codex dec none "codex send_message" "$(team_in collaborationsend_message target "$R")"
RK_HARNESS=codex dec none "codex wait_agent" "$(team_in collaborationwait_agent target "$R")"
RK_HARNESS=codex dec none "codex spawn, subagent" "$(jq -n --arg w "$R" '{tool_name: "collaborationspawn_agent", agent_id: "a1", cwd: $w, tool_input: {task_name: "t_1_jr1"}}')"
RK_HARNESS=codex CLAUDE_PROJECT_DIR="$N" dec deny "codex spawn, stdin cwd wins" "$(team_in collaborationspawn_agent task_name "$R")"
RK_HARNESS=codex CLAUDE_PROJECT_DIR="$R" dec none "codex spawn, a project dir of another shell" "$(team_in collaborationspawn_agent task_name "$N")"
# under opencode (spec W3 last bullet, R14): shell by the shell rules; edit, write, patch and
# Code Mode's worktree remove and automation_create are edits; a lead's subagent brief where a
# ledger is (the stdin cwd only); read tools and questions pass
oc_in() { jq -n --arg t "$1" --arg w "$2" --argjson i "$3" '{tool_name: $t, cwd: $w, session_id: "ses_x", tool_input: $i}'; }
OCB='{"agent": "general", "description": "T-1 jr1", "prompt": "DELIVERABLE: x\nTASK: T-1"}'
RK_HARNESS=opencode dec deny "opencode shell rm" "$(oc_in shell "$N" '{"command": "rm notes.txt"}')"
RK_HARNESS=opencode dec deny "opencode worktree remove" "$(oc_in shell "$N" '{"command": "git worktree remove ../w"}')"
RK_HARNESS=opencode dec none "opencode shell git status" "$(oc_in shell "$N" '{"command": "git status", "description": "d"}')"
RK_HARNESS=opencode dec deny "opencode edit ledger" "$(oc_in edit "$R" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')"
RK_HARNESS=opencode dec deny "opencode write, no ledger" "$(oc_in write "$N" '{"path": "a.txt", "content": "x"}')"
RK_HARNESS=opencode dec deny "opencode patch add" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Add File: a.txt\n+x\n*** End Patch"}')"
for t in opencode_worktree_remove automation_create automation.create; do  # DB-259
  RK_HARNESS=opencode dec deny "opencode Code Mode $t" "$(oc_in "$t" "$N" '{}' | jq '. + {codemode: true}')"
done
RK_HARNESS=opencode dec deny "opencode subagent brief" "$(oc_in subagent "$R" "$OCB")"
RK_HARNESS=opencode dec none "opencode subagent brief, no ledger" "$(oc_in subagent "$N" "$OCB")"
RK_HARNESS=opencode dec none "opencode subagent brief, child" "$(oc_in subagent "$R" "$OCB" | jq '. + {agent_id: "ses_c"}')"
RK_HARNESS=opencode dec none "opencode subagent, no brief" "$(oc_in subagent "$R" '{"agent": "general", "prompt": "look up X"}')"
RK_HARNESS=opencode CLAUDE_PROJECT_DIR="$R" dec none "opencode brief, stdin cwd wins" "$(oc_in subagent "$N" "$OCB")"
for t in read glob grep list question execute opencode_worktree_list; do
  RK_HARNESS=opencode dec none "opencode $t passes" "$(oc_in "$t" "$R" '{"command": "rm x", "path": "pm/ledger.jsonl"}')"
done
# opencode's tool names mean nothing under another harness: they pass as before (G3)
for h in claude-code codex; do
  RK_HARNESS=$h dec none "$h: shell rm passes" "$(oc_in shell "$N" '{"command": "rm notes.txt"}')"
  RK_HARNESS=$h dec none "$h: edit ledger passes" "$(oc_in edit "$R" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')"
  RK_HARNESS=$h dec none "$h: write status passes" "$(oc_in write "$R" '{"path": "pm/STATUS.md", "content": "x"}')"
  RK_HARNESS=$h dec none "$h: patch delete passes" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch"}')"
  RK_HARNESS=$h dec none "$h: subagent brief passes" "$(oc_in subagent "$R" "$OCB")"
  RK_HARNESS=$h dec none "$h: worktree remove passes" "$(oc_in opencode_worktree_remove "$N" '{}')"
done
r="$(RK_HARNESS=opencode "$BASH" "$L" pre-tool <<<"$(oc_in edit "$R" '{"path": "pm/ledger.jsonl"}')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
is opencode-reason "$NW $I7O" "$r"

# ---- Mistral Vibe (0.3.5, W1, W6): rk gets a second word, so an rk 0.3.4 (which exits 2 on
# it) leaves the refusals to the launcher; every answer is Vibe's JSON or nothing
for ev in start prompt pre-tool; do
  out="$(printf '%s' "$in" | RK_HARNESS=vibe RK_BIN="$F/ok" bash "$L" $ev)"; is "vibe-call-$ev" "ok hook $ev vibe" "$out"
  is "vibe-call-$ev-in" "$in" "$(cat "$F/ok.in")"
  for h in claude-code codex opencode; do
    out="$(RK_HARNESS=$h RK_BIN="$F/ok" bash "$L" $ev <<<"$in")"; is "$h-call-$ev" "ok hook $ev" "$out"
  done
done
mk rk034 '/bin/cat >/dev/null; [ $# -le 2 ] || exit 2'   # silent on one word, as 0.3.4 on Vibe's tools
CH=child-0123456789abcdef01234567 LD=509e15ad-ea62-5f4a-d5bd-42938900063d
vb_in() { # vb_in <tool> <cwd> <tool_input> [session_id] [parent_session_id]
  jq -n --arg t "$1" --arg w "$2" --argjson i "$3" --arg s "${4:-$LD}" --arg p "${5:-}" '{session_id: $s,
    transcript_path: "/t", cwd: $w, parent_session_id: (if $p == "" then null else $p end),
    hook_event_name: "pre_tool", tool_name: $t, tool_call_id: "c1", tool_input: $i}'
}
vjson() { # vjson <label> <output>: empty, or one JSON object with Vibe's keys only
  [ -z "$2" ] || printf '%s' "$2" | jq -se 'length == 1 and (.[0] | type == "object" and length > 0 and
    (keys - ["decision", "reason", "hook_specific_output", "system_message"]) == [])' >/dev/null 2>&1 ||
    { echo "FAIL $1 is not Vibe's JSON: $2"; fail=1; }
}
vdec() { # vdec <want> <label> <hook input>: as dec, in Vibe's form
  local b got
  for b in "" "$F/rk034" "$F/crash"; do
    got="$(RK_HARNESS=vibe RK_BIN="$b" "$BASH" "$L" pre-tool <<<"$3")" || { echo "FAIL $2 exit not 0"; fail=1; }
    vjson "$2" "$got"
    [ -z "$got" ] && got=none || got="$(printf '%s' "$got" | jq -r '.decision // "none"')"
    is "vibe $2 (rk ${b:-missing})" "$1" "$got"
  done
}
vwhy() { RK_HARNESS=vibe "$BASH" "$L" pre-tool <<<"$1" | jq -r .reason; }
for t in file_system.bash process.start; do
  vdec deny "$t rm" "$(vb_in $t "$N" '{"timeout": 120, "command": "rm x", "description": "d"}')"
  vdec deny "$t ledger write" "$(vb_in $t "$R" '{"command": "echo x > pm/ledger.jsonl"}')"
  vdec deny "$t worktree remove" "$(vb_in $t "$N" '{"command": "git worktree remove x"}')"
  vdec deny "$t worktree remove, child" "$(vb_in $t "$N" '{"command": "git worktree remove x"}' $CH $LD)"
  vdec none "$t ls" "$(vb_in $t "$R" '{"command": "ls -la"}')"
  vdec none "$t git diff, child" "$(vb_in $t "$R" '{"command": "git diff"}' $CH $LD)"
done
vdec deny "process.start rm, its own cwd" "$(vb_in process.start "$N" '{"cwd": "sub", "command": "rm x", "env": {"A": "1"}}')"
# write_file and edit: every one, any file, ledger or not
for t in file_system.write_file file_system.edit; do
  vdec deny "$t ledger" "$(vb_in $t "$R" '{"file_path": "pm/ledger.jsonl", "content": "x"}')"
  vdec deny "$t README, no ledger" "$(vb_in $t "$N" '{"file_path": "README.md", "content": "x"}')"
done
# a brief: the lead's spawn or message with DELIVERABLE:; a worker is a child- session, and a
# parent_session_id alone (a forked or rewound lead) or an agent_id is none; the project
# folder is the input's cwd (a CLAUDE_PROJECT_DIR of another shell changes nothing)
for i in '{"name": "jr1", "message": "DELIVERABLE: x\nTASK: T-1"}' '{"name": "jr1", "instructions": "DELIVERABLE: x", "message": "go"}'; do
  vdec deny "spawn brief $i" "$(vb_in agents.spawn "$R" "$i")"
  vdec deny "spawn brief, forked lead $i" "$(vb_in agents.spawn "$R" "$i" $LD 11111111-2222-4333-8444-555555555555)"
  vdec none "spawn brief, child $i" "$(vb_in agents.spawn "$R" "$i" $CH $LD)"
  vdec none "spawn brief, no ledger $i" "$(vb_in agents.spawn "$N" "$i")"
done
vdec deny "spawn brief, agent_id in the input" "$(vb_in agents.spawn "$R" '{"agent_id": "a1", "message": "DELIVERABLE: x"}')"
vdec none "spawn, no brief" "$(vb_in agents.spawn "$R" '{"name": "a", "message": "look up X"}')"
vdec deny "send_message brief" "$(vb_in agents.send_message "$R" '{"agent_path": "/root/jr1", "message": "DELIVERABLE: x"}')"
vdec none "send_message brief, child" "$(vb_in agents.send_message "$R" '{"agent_path": "/root", "message": "DELIVERABLE: x"}' $CH $LD)"
CLAUDE_PROJECT_DIR="$R" vdec none "brief, inherited project dir with a ledger" "$(vb_in agents.spawn "$N" '{"message": "DELIVERABLE: x"}')"
CLAUDE_PROJECT_DIR="$N" vdec deny "brief, inherited project dir without a ledger" "$(vb_in agents.spawn "$R" '{"message": "DELIVERABLE: x"}')"
is vibe-brief-reason "A team brief is checked by rk brief-check. $I7V" "$(vwhy "$(vb_in agents.spawn "$R" '{"message": "DELIVERABLE: x"}')")"
# process.write: typed text is a shell line, base64 is refused, control keys alone pass
for i in '{"processId": "p", "text": "rm x"}' '{"processId": "p", "text": "ls\nrm x\n"}' '{"processId": "p", "text": "ls\n"}' \
  '{"processId": "p", "text": "y"}' '{"processId": "p", "text": "y", "bytesBase64": null}' '{"processId": "p", "bytesBase64": "cm0geAo="}' \
  '{"processId": "p", "text": "ls", "bytesBase64": "cm0geAo="}' '{"processId": "p", "text": "\u0003"}' '{"processId": "p", "text": "\u0015rm x"}' \
  '{"processId": "p", "text": "say \"bytesBase64\": \"x\""}' '{"processId": "p", "text": null}'; do
  vdec deny "process.write $i" "$(vb_in process.write "$N" "$i")"
done
for i in '{"processId": "p", "text": "ls -la"}' '{"processId": "p", "control": ["ctrl_c"]}'; do
  vdec none "process.write $i" "$(vb_in process.write "$N" "$i")"
done
# Vibe writes its input with json.dumps: a non-ASCII folder comes as \u escapes (jq -a). The
# launcher cannot look there, so it counts as a ledger repo for a brief, also when it is none
U="$(mktemp -d)"; mkdir -p "$U/Müller/pm" "$U/Möller"; : > "$U/Müller/pm/ledger.jsonl"
va_in() { vb_in "$@" | jq -a .; }
has vibe-escaped-cwd 'M\u00fcller' "$(va_in vibe.todo "$U/Müller" '{}')"
vdec deny "spawn brief, non-ASCII repo" "$(va_in agents.spawn "$U/Müller" '{"message": "DELIVERABLE: x"}')"
vdec none "spawn brief, non-ASCII repo, child" "$(va_in agents.spawn "$U/Müller" '{"message": "DELIVERABLE: x"}' $CH $LD)"
vdec deny "spawn brief, non-ASCII folder without a ledger (the cost)" "$(va_in agents.spawn "$U/Möller" '{"message": "DELIVERABLE: x"}')"
vdec none "spawn brief, a backslash before a u is no escape" "$(va_in agents.spawn 'D:\uni\repo' '{"message": "DELIVERABLE: x"}')"
vdec none "bash ls, non-ASCII file name" "$(va_in file_system.bash "$U/Müller" '{"command": "cat Müller.txt"}')"
# any other tool, and an odd input: no output; a shell tool without a readable command: deny
for t in vibe.todo file_system.read_file process.output ui.ask_user_question Bash; do
  vdec none "$t passes" "$(vb_in $t "$R" '{"command": "rm x", "text": "rm x", "file_path": "pm/ledger.jsonl", "message": "DELIVERABLE: x"}')"
done
for i in '' '{"tool_input": {"command": "rm x"}}' '[]'; do vdec none "odd input $i" "$i"; done
for i in '{"tool_name": "file_system.bash"' '{"tool_name": "file_system.bash"}'; do vdec deny "no command $i" "$i"; done
# Vibe's tool names mean nothing under another harness
for h in claude-code codex opencode; do
  RK_HARNESS=$h dec none "$h: file_system.bash passes" "$(vb_in file_system.bash "$N" '{"command": "rm x"}')"
  RK_HARNESS=$h CLAUDE_PROJECT_DIR="$R" dec none "$h: file_system.edit passes" "$(vb_in file_system.edit "$R" '{"file_path": "pm/ledger.jsonl"}')"
  RK_HARNESS=$h CLAUDE_PROJECT_DIR="$R" dec none "$h: agents.spawn passes" "$(vb_in agents.spawn "$R" '{"message": "DELIVERABLE: x"}')"
  RK_HARNESS=$h dec none "$h: process.write passes" "$(vb_in process.write "$N" '{"text": "rm x"}')"
done
# the text: the same reason, no word of Claude
r="$(vwhy "$(vb_in file_system.bash "$N" '{"command": "rm x"}')")"
is vibe-shell-reason "$NW $I7V" "$r"; lacks vibe-shell-reason "Claude" "$r"
is vibe-edit-reason "$NW $I7V" "$(vwhy "$(vb_in file_system.edit "$R" '{"file_path": "pm/ledger.jsonl"}')")"
# the notices: system_message on each event, start has the context too
for b in "" "$F/rk034" "$F/crash"; do
  for ev in start prompt pre-compact post-compact bogus ''; do
    out="$(RK_HARNESS=vibe RK_BIN="$b" "$BASH" "$L" $ev <<<'{}')"; is "vibe-$ev-exit" 0 $?
    t="vibe ${ev:-none} (rk ${b:-missing})"; vjson "$t" "$out"
    m="$(printf '%s' "$out" | jq -r .system_message)"
    case "$b" in
      '') has "$t" "$I7V" "$m";;
      *) has "$t" "rk at $b failed on its hook entry (rk hook ${ev:-<none>} vibe, exit " "$m"
         has "$t" "turn research-kit off: $(way vibe)" "$m";;   # D-555: both ways out, old or crashed too
    esac
    c="$(printf '%s' "$out" | jq -r '.hook_specific_output.additional_context // ""')"
    case "$ev" in
      start) has "$t" "$OFF" "$m"; is "$t context" "$m $ASK" "$c";;
      prompt) is "$t context" "$m $ASK" "$c";;   # the model is told to pass it on with every prompt
      *) is "$t context" "" "$c";;
    esac
  done
done
# the pass-on text: the same on every harness's start and prompt, with that harness's way out
# (Claude Code, Codex and opencode read hookSpecificOutput.additionalContext; their
# systemMessage is the user's notice; Codex's start and prompt output is JSON, not "# " text)
for h in claude-code codex opencode; do
  for ev in start prompt; do
    out="$(RK_HARNESS=$h RK_BIN="" "$BASH" "$L" $ev <<<'{}')"; t="$h $ev missing"; json "$t" "$out"
    m="$(printf '%s' "$out" | jq -r .systemMessage)"; c="$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)"
    has "$t" "turn research-kit off: $(way $h)." "$m"; has "$t" "turn research-kit off: $(way $h)." "$c"
    has "$t" "$ASK" "$c"; lacks "$t" "turn research-kit off: $(way vibe)" "$c"
    want=SessionStart; [ "$ev" != prompt ] || want=UserPromptSubmit
    is "$t-event" "$want" "$(printf '%s' "$out" | jq -r .hookSpecificOutput.hookEventName)"
  done
done
# every refusal names both ways out: the install line (or the upgrade line) and turning it off
for h in claude-code codex opencode vibe; do
  for b in "" "$F/old"; do
    case $h in
      vibe) rs="$(RK_HARNESS=$h RK_BIN="$b" "$BASH" "$L" pre-tool <<<"$(vb_in file_system.write_file "$R" '{"file_path": "a"}')" | jq -r .reason)";;
      *) rs="$(RK_HARNESS=$h RK_BIN="$b" "$BASH" "$L" pre-tool <<<"$(ed Write "$R/a")" | jq -r .hookSpecificOutput.permissionDecisionReason)";;
    esac
    t="refusal $h (rk ${b:-missing})"
    has "$t" "turn research-kit off: $(way $h)." "$rs"
    case "$b" in '') has "$t" 'uv tool install' "$rs";; *) has "$t" 'uv tool upgrade research-kit' "$rs";; esac
  done
done
# rk answering: its deny (or no decision) is passed on as it is, the fallback does not run
mk deny 'cat >/dev/null; echo "{\"hookSpecificOutput\": {\"hookEventName\": \"PreToolUse\", \"permissionDecision\": \"deny\", \"permissionDecisionReason\": \"rk says no\"}}"'
out="$(RK_BIN="$F/deny" bash "$L" pre-tool <<<"$(bash_in ls)")"; has rk-deny '"rk says no"' "$out"
out="$(RK_BIN="$F/ok" bash "$L" pre-tool <<<"$(bash_in 'rm f')")"; is rk-pass "ok hook pre-tool" "$out"

# ---- a hook that crashed (rk exits 70: the call may run, 71: it stays refused, its last line
# names the exception): the text says so and never sends the user to an upgrade
mk pass70 '/bin/cat >/dev/null; echo "half an answer"; echo "KeyError in _simple, hook/shell.py line 7"; exit 70'
mk stay71 '/bin/cat >/dev/null; echo "KeyError in _simple, hook/shell.py line 7"; exit 71'
CR='rk crashed in its hook (rk hook pre-tool: KeyError in _simple, hook/shell.py line 7)'
for h in claude-code codex opencode; do
  t="crash-pass-$h"; out="$(RK_HARNESS=$h RK_BIN="$F/pass70" /bin/bash "$L" pre-tool <<<"$(bash_in 'npm test')")"; rc=$?
  is "$t-exit" 0 "$rc"; json "$t" "$out"; is "$t-lines" 1 "$(printf '%s\n' "$out" | grep -c '')"
  is "$t" null "$(printf '%s' "$out" | jq -c .hookSpecificOutput)"
  m="$(printf '%s' "$out" | jq -r .systemMessage)"
  has "$t" "$CR" "$m"; has "$t" "was off for this one call" "$m"; has "$t" "/issues" "$m"
  for w in "older than" "upgrade" "half an answer" "disable"; do lacks "$t" "$w" "$m"; done
done
out="$(RK_HARNESS=vibe RK_BIN="$F/pass70" /bin/bash "$L" pre-tool <<<"$(vb_in file_system.bash "$N" '{"command": "npm test"}')")"
vjson crash-pass-vibe "$out"; is crash-pass-vibe null "$(printf '%s' "$out" | jq -c .decision)"
has crash-pass-vibe "rk hook pre-tool vibe: KeyError" "$(printf '%s' "$out" | jq -r .system_message)"
for c in "$(bash_in 'rm f')" "$(ed Edit "$R/pm/ledger.jsonl")"; do
  r="$(RK_BIN="$F/stay71" /bin/bash "$L" pre-tool <<<"$c" | jq -r '.hookSpecificOutput | select(.permissionDecision == "deny").permissionDecisionReason')"
  has crash-stay "$CR" "$r"; has crash-stay "refused and did not run" "$r"
  lacks crash-stay "older than" "$r"; lacks crash-stay "upgrade" "$r"
done
r="$(RK_HARNESS=vibe RK_BIN="$F/stay71" /bin/bash "$L" pre-tool <<<"$(vb_in file_system.bash "$N" '{"command": "rm x"}')" | jq -r 'select(.decision == "deny").reason')"
has crash-stay-vibe "refused and did not run" "$r"
is crash-stay-read "" "$(RK_BIN="$F/stay71" bash "$L" pre-tool <<<"$(bash_in 'ls -la')")"
is crash-stay-tool "" "$(RK_BIN="$F/stay71" bash "$L" pre-tool <<<'{"tool_name": "Read", "tool_input": {}}')"
for ev in start prompt post-compact pre-compact subagent-stop; do
  out="$(RK_BIN="$F/pass70" /bin/bash "$L" $ev <<<'{}')"; t="crash-$ev"
  has "$t" "rk crashed in its hook (rk hook $ev: KeyError" "$out"
  for w in "older than" "upgrade" "every edit" "installed rk" "does not run"; do lacks "$t" "$w" "$out"; done
done
# without the line rk prints after a crash the code is another program's: refused as before
mk bare70 '/bin/cat >/dev/null; exit 70'
r="$(RK_BIN="$F/bare70" bash "$L" pre-tool <<<"$(bash_in 'npm test')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has crash-no-line "exit 70): it is older than this plugin, or broken" "$r"

# ---- hooks.json: every event goes through the launcher, 30 s per call, matchers unchanged
J="$HOOKS/hooks.json"; json hooks.json "$(cat "$J")"
got="$(jq -r '.hooks | to_entries[] | .key as $e | .value[] | "\($e)|\(.matcher // "")|\(.hooks[] | "\(.command)|\(.timeout)")"' "$J")"
want='UserPromptSubmit||RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" prompt|30
PreCompact||RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" pre-compact|30
SessionStart|compact|RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" post-compact|30
SessionStart|startup|resume|clear|fork|RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" start|30
SubagentStart||RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" subagent-start|30
SubagentStop||RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" subagent-stop|30
PreToolUse|Bash|PowerShell|RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" pre-tool|30
PreToolUse|Agent|SendMessage|Edit|Write|MultiEdit|AskUserQuestion|RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" pre-tool|30'
is hooks.json "$(printf '%s\n' "$want" | sort)" "$(printf '%s\n' "$got" | sort)"
# the launcher never allows (D-309) and holds no copy of rk's guards (D-537)
[ "$(grep -cE "[\"']allow[\"']|permissionDecision.*allow" "$L")" = 0 ] || { echo "FAIL rk-hook.sh has an allow"; fail=1; }
[ "$(grep -cE 'rmtree|waste|LEDGER\.md|ledger\.jsonl.*KIND' "$L")" = 0 ] || { echo "FAIL rk-hook.sh holds guard rules"; fail=1; }

[ "$fail" = 0 ] && green=1 && echo "rk-hook launcher tests ok"
exit "$fail"
