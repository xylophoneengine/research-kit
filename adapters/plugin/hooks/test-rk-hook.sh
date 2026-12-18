#!/bin/bash
# Self-check for the hook launcher rk-hook.sh (D-421, 0.3.2 W1): which rk it runs, how it
# hands rk the input, and what it does when rk is missing, too old (exit 2 on `hook`) or
# crashes: exit 0, a notice the user sees, and its own refusals for pre-tool (B1, N1, N3).
# Fake rks only; the hook rules themselves are pinned by test-guard-delete.sh,
# test-ledger-guard.sh, test-handoff-hook.sh and test-recall-hook.sh through this launcher.
# /bin/bash <suite> tests the launcher under bash 3.2. Prints FAIL lines, exits 1 on any.
HOOKS="$(cd "$(dirname "$0")" && pwd)"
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
I7='[research-kit] rk is not installed: run "uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address), then start a new session. Until then team briefs are refused and the start block and decision pointers are off.'
OFF='Also off until then: the compaction handoff lines, the kit notice, and the teammate command and report-name rules.'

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
P1="$(mktemp -d)"; cp "$F/other" "$P1/rk"
out="$(RK_HOOK_BIN="$F/ok" RK_BIN="$F/other" PATH="$P1:$PATH" bash "$L" start)"; is order-hookbin "ok hook start" "$out"
out="$(RK_BIN="$F/ok" PATH="$P1:$PATH" bash "$L" prompt)"; is order-rkbin "ok hook prompt" "$out"
out="$(PATH="$P1:$PATH" bash "$L" prompt)"; is order-path "other hook prompt" "$out"
mkdir -p "$HOME/.local/bin"; cp "$F/ok" "$HOME/.local/bin/rk"
out="$(bash "$L" pre-compact)"; is order-localbin "ok hook pre-compact" "$out"
out="$(PATH="$P1:$PATH" bash "$L" pre-compact)"; is order-path-first "other hook pre-compact" "$out"
# a non-executable RK_HOOK_BIN or RK_BIN, or a folder, counts as missing: the next one runs
out="$(RK_HOOK_BIN="$F/noexec" RK_BIN="$F/dir" bash "$L" start)"; is order-noexec "ok hook start" "$out"
rm -f "$HOME/.local/bin/rk"
out="$(RK_BIN="$F/noexec" bash "$L" prompt)"; is noexec-missing "{\"systemMessage\": \"${I7//\"/\\\"}\"}" "$out"
# an empty PATH entry is not the current folder: an rk there never runs
out="$(cd "$P1" && PATH=":$PATH:" bash "$L" prompt)"; has empty-entry "rk is not installed" "$out"
# Windows (OSTYPE msys or cygwin): rk.exe, never a plain rk
W="$(mktemp -d)"; cp "$F/ok" "$W/rk.exe"; cp "$F/other" "$W/rk"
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
# a paused input is read to its end (crit8 B1)
{ printf '%s' "${in:0:20}"; sleep 3; printf '%s' "${in:20}"; } | RK_BIN="$F/ok" bash "$L" pre-tool >/dev/null
is paused-in "$in" "$(cat "$F/ok.in")"
# a big input (200 kB) whole
big="{\"prompt\": \"$(printf '%0200000d' 0)\"}"
printf '%s' "$big" | RK_BIN="$F/ok" bash "$L" prompt >/dev/null; is big-in "$big" "$(cat "$F/ok.in")"
# a stdin that stays open and sends nothing: rk runs with an empty input within ~2 s (DB-197)
s0=$SECONDS; out="$(RK_BIN="$F/ok" bash "$L" start < <(sleep 9))"
[ $((SECONDS - s0)) -le 4 ] || { echo "FAIL silent stdin took $((SECONDS - s0)) s"; fail=1; }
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
        is "$t-event" SessionStart "$(printf '%s' "$out" | jq -r .hookSpecificOutput.hookEventName)";;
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

# ---- pre-tool without a working rk: the launcher's own refusals (D-284, D-297, D-421)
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
for c in 'rm -rf x' 'rm f' 'rmdir d' 'unlink f' 'git rm f' 'git rm -r --cached d' 'find . -name "*.o" -delete' \
  'git clean -fdx' "python3 -c \"import shutil; shutil.rmtree('x')\"" "python3 -c 'import os; os.remove(\"f\")'" \
  "python3 -c 'from pathlib import Path; Path(\"f\").unlink()'" 'ls; RM -RF x' $'echo x\nrm f' 'srm f' 'npx rimraf d' \
  'echo x > pm/ledger.jsonl' 'echo x >> pm/ledger.jsonl' 'echo x >>pm/STATUS.md' 'date | tee -a pm/inbox.jsonl' \
  'cp /tmp/l pm/ledger.jsonl' 'mv x ./pm//ledger.jsonl' 'cp pm/ledger.jsonl /tmp/s/pm/ledger.jsonl' \
  'printf x > pm/stages/03b/LEDGER.md' 'echo x > C:\r\pm\ledger.jsonl' \
  '"rm" -rf build' "'rm' -rf build" 'r\m -rf build' 'rsync -a --delete a/ b/' 'rsync -a --remove-source-files a/ b/' \
  'truncate -s 0 pm/ledger.jsonl' 'sed -i 1d pm/ledger.jsonl' 'sed -i.bak 1d pm/STATUS.md' 'sed -Ei s/a/b/ pm/inbox.jsonl' \
  'ln -sf /dev/null pm/ledger.jsonl' 'dd if=/dev/null of=pm/ledger.jsonl'; do
  CLAUDE_PROJECT_DIR="$N" dec deny "deny: $c" "$(bash_in "$c")"
done
# D-464: a writer word (tee ... ln, sed -i, dd of=) plus an rk-only path, or a quoted rm
# (I2), in any command part (split at ; & | ( ) ` && ||) unless the part starts with a
# plain read (grep rg cat head tail wc ls, git grep|log|diff|show)
for c in 'for f in a; do cp a pm/ledger.jsonl; done' 'if x; then mv a pm/STATUS.md; fi' \
  'sudo tee pm/ledger.jsonl' 'xargs cp a pm/ledger.jsonl' '{ tee pm/ledger.jsonl; }' \
  'echo `cp a pm/ledger.jsonl`' 'ls && cp a pm/ledger.jsonl' '(mv a pm/STATUS.md)' \
  'ls; "rm" -rf x' 'sudo "rm" -rf x' 'rsync -a --del a/ b/' \
  'sudo -u x tee pm/ledger.jsonl' 'env A=1 cp a pm/ledger.jsonl' 'nice cp a pm/ledger.jsonl' \
  'exec mv a pm/STATUS.md' 'xargs -I{} cp {} pm/ledger.jsonl' 'time -p cp a pm/ledger.jsonl' \
  '! cp a pm/ledger.jsonl' 'command -p install a pm/inbox.jsonl' 'git log | tee pm/ledger.jsonl' \
  'grep x f && cp a pm/ledger.jsonl' 'ls; undo cp a pm/ledger.jsonl' \
  'sudo -u x "rm" -rf build' "env A=1 'rm' x" 'nice "rm" x'; do
  CLAUDE_PROJECT_DIR="$N" dec deny "deny: $c" "$(bash_in "$c")"
done
for c in 'ls -la' 'grep -n x pm/ledger.jsonl' 'cat pm/ledger.jsonl > /tmp/x' 'cp pm/ledger.jsonl /tmp/x' \
  'git commit -m "remove the warm cache"' 'echo a-rm-b' 'python3 -c "print(1)"' 'git worktree list' 'rk list' \
  'sed -n 1p pm/ledger.jsonl' 'sed --expression=1p pm/ledger.jsonl' 'rsync -a a/ b/' 'ln -s pm/ledger.jsonl /tmp/l' \
  'dd if=pm/ledger.jsonl of=/tmp/x' 'git add pm/ledger.jsonl'; do
  CLAUDE_PROJECT_DIR="$R" dec none "pass: $c" "$(bash_in "$c")"
done
CLAUDE_PROJECT_DIR="$N" dec ask "worktree remove" "$(bash_in 'git worktree remove ../w')"
CLAUDE_PROJECT_DIR="$N" dec deny "worktree remove, subagent" \
  "$(jq -n '{tool_name: "Bash", agent_id: "a1", tool_input: {command: "git worktree remove ../w"}}')"
dec deny "PowerShell Remove-Item" "$(jq -n '{tool_name: "PowerShell", tool_input: {command: "Remove-Item -Recurse x"}}')"
# a delete's reason has no install line; the waste helper ships with rk (W5), so it names
# rk guide waste for the path
r="$(bash "$L" pre-tool <<<"$(bash_in 'rm f')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
lacks delete-reason "rk is not installed" "$r"; has delete-reason "bash <the waste.sh rk ships: rk guide waste> <who>" "$r"
# Edit, Write, MultiEdit of a ledger file and a team brief: denied only where a ledger is
# (the project folder, a parent up to its git top level, or a linked worktree's main checkout)
ed() { jq -n --arg t "$1" --arg p "$2" '{tool_name: $t, tool_input: {file_path: $p}}'; }
for t in Edit Write MultiEdit; do
  for p in "$R/pm/ledger.jsonl" "$R/pm/status.md" "$R/pm/viewer-notes.jsonl" "$R/pm/stages/01/LEDGER.md" 'C:\\r\\PM\\Ledger.jsonl'; do
    CLAUDE_PROJECT_DIR="$R" dec deny "$t $p" "$(ed "$t" "$p")"
    CLAUDE_PROJECT_DIR="$N" dec none "$t $p, no ledger" "$(ed "$t" "$p")"
  done
  CLAUDE_PROJECT_DIR="$R" dec none "$t README" "$(ed "$t" "$R/README.md")"
done
CLAUDE_PROJECT_DIR="$R/sub" dec deny "Edit from a subfolder" "$(ed Edit "$R/pm/ledger.jsonl")"
dec deny "Edit, ledger from the cwd field" "$(jq -n --arg c "$R" --arg p "$R/pm/ledger.jsonl" '{tool_name: "Edit", cwd: $c, tool_input: {file_path: $p}}')"
M="$(mktemp -d)"; WT="$(mktemp -d)"; mkdir -p "$M/pm" "$M/.git/worktrees/wt"; : > "$M/pm/ledger.jsonl"
printf 'gitdir: %s/.git/worktrees/wt\n' "$M" > "$WT/.git"
CLAUDE_PROJECT_DIR="$WT" dec deny "Write in a linked worktree" "$(ed Write "$WT/pm/ledger.jsonl")"
r="$(CLAUDE_PROJECT_DIR="$R" bash "$L" pre-tool <<<"$(ed Edit "$R/pm/ledger.jsonl")" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has ledger-reason "pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool" "$r"
case "$r" in *" $I7") ;; *) echo "FAIL ledger reason does not end with the install line: $r"; fail=1;; esac
brief() { jq -n --arg t "$1" '{tool_name: $t, tool_input: {prompt: "DELIVERABLE: x\nTASK: T-1", message: "DELIVERABLE: x"}}'; }
for t in Agent SendMessage; do
  CLAUDE_PROJECT_DIR="$R" dec deny "$t brief" "$(brief "$t")"
  CLAUDE_PROJECT_DIR="$N" dec none "$t brief, no ledger" "$(brief "$t")"
  CLAUDE_PROJECT_DIR="$R" dec none "$t, no brief" "$(jq -n --arg t "$t" '{tool_name: $t, tool_input: {prompt: "look up X"}}')"
done
CLAUDE_PROJECT_DIR="$R" dec none "AskUserQuestion" '{"tool_name": "AskUserQuestion", "tool_input": {"questions": []}}'
# another tool than the matchers' (arch4 I5): no output, whatever its input holds
CLAUDE_PROJECT_DIR="$R" dec none "another tool" '{"tool_name": "Read", "tool_input": {"command": "rm -rf x", "file_path": "pm/ledger.jsonl"}}'
CLAUDE_PROJECT_DIR="$N" dec deny "no tool_name: a shell command (0.3.1 rows)" '{"tool_input": {"command": "rm -rf x"}}'
r="$(CLAUDE_PROJECT_DIR="$R" "$BASH" "$L" pre-tool <<<"$(brief Agent)" | jq -r .hookSpecificOutput.permissionDecisionReason)"
is brief-reason "A team brief is checked by rk brief-check. $I7" "$r"
# under Codex (spec W3): an apply_patch Delete File header, or a header naming a file only rk
# writes; a spawn or follow-up (a brief); ask becomes deny with rk's Codex line (T3); the
# project folder is the stdin cwd only
CX='Codex cannot ask: the user runs this line in their own terminal.'
patch_in() { jq -n --arg c "$1" --arg w "$2" '{tool_name: "apply_patch", cwd: $w, tool_input: {command: $c}}'; }
team_in() { jq -n --arg t "$1" --arg k "$2" --arg w "$3" '{tool_name: $t, cwd: $w, tool_input: {($k): "t_1_jr1", message: "gAAAAABopaque"}}'; }
RK_HARNESS=codex dec deny "codex patch delete" "$(patch_in $'*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch' "$N")"
RK_HARNESS=codex dec deny "codex patch ledger" "$(patch_in $'*** Begin Patch\n*** Update File: pm/ledger.jsonl\n@@\n-x\n+y\n*** End Patch' "$R")"
RK_HARNESS=codex dec deny "codex patch move onto status" "$(patch_in $'*** Begin Patch\n*** Update File: a.txt\n*** Move to: pm/STATUS.md\n*** End Patch' "$R")"
RK_HARNESS=codex dec none "codex patch ledger, no ledger" "$(patch_in $'*** Begin Patch\n*** Update File: pm/ledger.jsonl\n*** End Patch' "$N")"
RK_HARNESS=codex dec none "codex patch add" "$(patch_in $'*** Begin Patch\n*** Add File: a.txt\n+x\n*** End Patch' "$R")"
RK_HARNESS=codex dec none "codex patch, delete line as content" "$(patch_in $'*** Begin Patch\n*** Add File: a.md\n+*** Delete File: x\n*** End Patch' "$R")"
# codex-rs trims header lines: padding before *** is still a header (T3 parity)
RK_HARNESS=codex dec deny "codex patch delete, padded" "$(patch_in $'*** Begin Patch\n  *** Delete File: notes.txt\n*** End Patch' "$N")"
RK_HARNESS=codex dec deny "codex patch ledger, tab-padded" "$(patch_in $'*** Begin Patch\n\t*** Update File: pm/ledger.jsonl\n*** End Patch' "$R")"
RK_HARNESS=codex dec deny "codex patch ledger, CRLF" "$(patch_in $'*** Begin Patch\r\n*** Update File: pm/ledger.jsonl\r\n*** End Patch\r\n' "$R")"
r="$(RK_HARNESS=codex "$BASH" "$L" pre-tool <<<"$(patch_in $'*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch' "$N")" | jq -r .hookSpecificOutput.permissionDecisionReason)"
# one delete reason; on Codex the lead asks first (C16, D-460, hook.py _delete_deny)
w="$("$BASH" "$L" pre-tool <<<"$(bash_in 'rm f')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has claude-code-delete-reason "<path>); it asks the user. Temp/" "$w"
has claude-code-delete-reason-write "with the Write tool instead of a heredoc" "$w"
cw="${w/it asks the user./ask the user first (numbered options), then run it.}"
is codex-delete-reason "${cw/with the Write tool/with apply_patch}" "$r"
lacks codex-delete-reason-no-write-tool "Write tool" "$r"
# a shell line that runs apply_patch gets the patch checks under Codex only (T3 parity)
ap=$'apply_patch <<\'EOF\'\n*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch\nEOF'
RK_HARNESS=codex dec deny "codex shell apply_patch delete" "$(bash_in "$ap")"
dec none "shell apply_patch delete, claude-code unchanged" "$(bash_in "$ap")"
# (a): a relative header is read from stdin cwd and tool_input.workdir (I1); after a cd
# (or pushd) any relative header with a file name only rk writes counts; #12: apply-patch
cbash_in() { jq -n --arg c "$1" --arg w "$2" '{tool_name: "Bash", cwd: $w, tool_input: {command: $c}}'; }
up=$'apply_patch <<\'EOF\'\n*** Begin Patch\n*** Update File: ledger.jsonl\n*** End Patch\nEOF'
RK_HARNESS=codex dec deny "codex patch ledger, cwd in pm" "$(patch_in $'*** Begin Patch\n*** Update File: ledger.jsonl\n*** End Patch' "$R/pm")"
RK_HARNESS=codex dec deny "codex shell cd pm apply_patch ledger" "$(cbash_in "cd pm && $up" "$R")"
RK_HARNESS=codex dec deny "codex shell pushd pm apply_patch ledger" "$(cbash_in "pushd pm; $up" "$R")"
dec none "shell cd pm apply_patch, claude-code unchanged" "$(cbash_in "cd pm && $up" "$R")"
RK_HARNESS=codex dec none "codex shell cd pm apply_patch add" "$(cbash_in $'cd pm && apply_patch <<\'EOF\'\n*** Begin Patch\n*** Add File: notes.md\n+x\n*** End Patch\nEOF' "$R")"
# a cd anywhere in the line counts (after an earlier patch too); GNU env -C / --chdir
RK_HARNESS=codex dec deny "codex shell two patches, cd between" "$(cbash_in $'apply_patch <<\'EOF\'\n*** Begin Patch\n*** Add File: notes.md\n+x\n*** End Patch\nEOF\n'"cd pm && $up" "$R")"
for e in 'env --chdir=pm' 'env -C pm' 'env --chdir pm'; do
  RK_HARNESS=codex dec deny "codex shell $e apply_patch ledger" "$(cbash_in "$e $up" "$R")"
done
RK_HARNESS=codex dec deny "codex shell apply_patch ledger, workdir pm" \
  "$(jq -n --arg c "$up" --arg w "$R" '{tool_name: "Bash", cwd: $w, tool_input: {command: $c, workdir: "pm"}}')"
RK_HARNESS=codex dec deny "codex shell --codex-run-as-apply-patch delete" \
  "$(bash_in $'codex --codex-run-as-apply-patch \'*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch\'')"
for t in "collaborationspawn_agent task_name" "collaborationfollowup_task target"; do
  set -- $t
  RK_HARNESS=codex dec deny "codex $1" "$(team_in "$1" "$2" "$R")"
  RK_HARNESS=codex dec none "codex $1, no ledger" "$(team_in "$1" "$2" "$N")"
done
RK_HARNESS=codex dec none "codex send_message" "$(team_in collaborationsend_message target "$R")"
RK_HARNESS=codex dec none "codex spawn, subagent" "$(jq -n --arg w "$R" '{tool_name: "collaborationspawn_agent", agent_id: "a1", cwd: $w, tool_input: {task_name: "t_1_jr1"}}')"
RK_HARNESS=codex CLAUDE_PROJECT_DIR="$N" dec deny "codex spawn, stdin cwd wins" "$(team_in collaborationspawn_agent task_name "$R")"
RK_HARNESS=codex CLAUDE_PROJECT_DIR="$N" dec deny "codex worktree remove" "$(bash_in 'git worktree remove ../w')"
r="$(RK_HARNESS=codex CLAUDE_PROJECT_DIR="$N" "$BASH" "$L" pre-tool <<<"$(bash_in 'git worktree remove ../w')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
case "$r" in *" $CX") ;; *) echo "FAIL codex ask reason lacks the Codex line: $r"; fail=1;; esac
CLAUDE_PROJECT_DIR="$N" dec ask "worktree remove, claude-code still asks" "$(bash_in 'git worktree remove ../w')"
# under opencode (spec W3 last bullet, R14): shell by the shell rules, edit and write by
# the key path, a lead's subagent brief, a patch over the whole input; the project folder
# is the stdin cwd only; an ask stays an ask (opencode prompts); DB-251 tails
oc_in() { jq -n --arg t "$1" --arg w "$2" --argjson i "$3" '{tool_name: $t, cwd: $w, session_id: "ses_x", tool_input: $i}'; }
OCB='{"agent": "general", "description": "T-1 jr1", "prompt": "DELIVERABLE: x\nTASK: T-1"}'
RK_HARNESS=opencode dec deny "opencode shell rm" "$(oc_in shell "$N" '{"command": "rm notes.txt"}')"
RK_HARNESS=opencode dec deny "opencode edit ledger" "$(oc_in edit "$R" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')"
RK_HARNESS=opencode dec deny "opencode write status" "$(oc_in write "$R" '{"path": "pm/STATUS.md", "content": "x"}')"
RK_HARNESS=opencode dec none "opencode write status, no ledger" "$(oc_in write "$N" '{"path": "pm/STATUS.md", "content": "x"}')"
RK_HARNESS=opencode CLAUDE_PROJECT_DIR="$R" dec none "opencode edit, stdin cwd wins" "$(oc_in edit "$N" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')"
RK_HARNESS=opencode CLAUDE_PROJECT_DIR="$N" dec deny "opencode edit, stdin cwd wins over a project dir without a ledger" "$(oc_in edit "$R" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')"
RK_HARNESS=opencode dec deny "opencode subagent brief" "$(oc_in subagent "$R" "$OCB")"
RK_HARNESS=opencode dec none "opencode subagent brief, no ledger" "$(oc_in subagent "$N" "$OCB")"
RK_HARNESS=opencode dec none "opencode subagent brief, child" "$(oc_in subagent "$R" "$OCB" | jq '. + {agent_id: "ses_c"}')"
RK_HARNESS=opencode dec none "opencode subagent, no brief" "$(oc_in subagent "$R" '{"agent": "general", "prompt": "look up X"}')"
RK_HARNESS=opencode dec deny "opencode patch delete" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch"}')"
RK_HARNESS=opencode dec deny "opencode patch ledger (key unknown)" "$(oc_in patch "$R" '{"input": "*** Begin Patch\n*** Update File: pm/ledger.jsonl\n*** End Patch"}')"
RK_HARNESS=opencode dec none "opencode patch ledger, no ledger" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Update File: pm/ledger.jsonl\n*** End Patch"}')"
RK_HARNESS=opencode dec deny "opencode patch ledger, header on the last line" "$(oc_in patch "$R" '{"patchText": "*** Begin Patch\n*** Update File: pm/ledger.jsonl"}')"
RK_HARNESS=opencode dec deny "opencode patch ledger, header on the last line, more keys" "$(oc_in patch "$R" '{"patchText": "*** Begin Patch\n*** Update File: pm/ledger.jsonl", "x": 1}')"
RK_HARNESS=opencode dec deny "opencode patch ledger, header on the first line" "$(oc_in patch "$R" '{"patchText": "*** Update File: pm/ledger.jsonl\n*** End Patch"}')"
RK_HARNESS=opencode dec deny "opencode patch delete, header on the last line" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Delete File: notes.txt"}')"
RK_HARNESS=opencode dec none "opencode patch ledger, header on the last line, no ledger" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Update File: pm/ledger.jsonl"}')"
RK_HARNESS=opencode dec none "opencode patch add, header on the last line" "$(oc_in patch "$R" '{"patchText": "*** Begin Patch\n*** Add File: a.txt"}')"
RK_HARNESS=opencode dec none "opencode patch add""$(oc_in patch "$R" '{"patchText": "*** Begin Patch\n*** Add File: a.txt\n+x\n*** End Patch"}')"
RK_HARNESS=opencode dec ask "opencode worktree remove still asks" "$(oc_in shell "$N" '{"command": "git worktree remove ../w"}')"
RK_HARNESS=opencode dec deny "opencode worktree remove, child" "$(oc_in shell "$N" '{"command": "git worktree remove ../w"}' | jq '. + {agent_id: "ses_c"}')"
RK_HARNESS=opencode dec none "opencode question tool passes" "$(oc_in question "$R" '{"questions": []}')"
# opencode's tool names mean nothing under another harness: they pass as before (G3)
for h in claude-code codex; do
  RK_HARNESS=$h dec none "$h: shell rm passes" "$(oc_in shell "$N" '{"command": "rm notes.txt"}')"
  RK_HARNESS=$h dec none "$h: edit ledger passes" "$(oc_in edit "$R" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')"
  RK_HARNESS=$h dec none "$h: write status passes" "$(oc_in write "$R" '{"path": "pm/STATUS.md", "content": "x"}')"
  RK_HARNESS=$h dec none "$h: patch delete passes" "$(oc_in patch "$N" '{"patchText": "*** Begin Patch\n*** Delete File: notes.txt\n*** End Patch"}')"
  RK_HARNESS=$h dec none "$h: subagent brief passes" "$(oc_in subagent "$R" "$OCB")"
done
r="$(RK_HARNESS=opencode "$BASH" "$L" pre-tool <<<"$(oc_in shell "$N" '{"command": "rm notes.txt"}')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has opencode-delete-reason "it asks the user." "$r"; has opencode-delete-write "the write or edit tool" "$r"; lacks opencode-delete-no-claude "Write tool" "$r"
r="$(RK_HARNESS=opencode "$BASH" "$L" pre-tool <<<"$(oc_in edit "$R" '{"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}')" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has opencode-ledger-tail "the fix is by hand, outside the agent, so ask the user." "$r"; lacks opencode-ledger-no-claude "Claude" "$r"
r="$(RK_HARNESS=codex "$BASH" "$L" pre-tool <<<"$(patch_in $'*** Begin Patch\n*** Update File: pm/ledger.jsonl\n*** End Patch' "$R")" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has codex-ledger-tail "the fix is by hand, outside the agent: ask the user first (numbered options)." "$r"; lacks codex-ledger-no-claude "Claude" "$r"
r="$(CLAUDE_PROJECT_DIR="$R" "$BASH" "$L" pre-tool <<<"$(ed Edit "$R/pm/ledger.jsonl")" | jq -r .hookSpecificOutput.permissionDecisionReason)"
has claude-code-ledger-tail "the fix is by hand outside Claude, so ask the user." "$r"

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
VX='Vibe hooks cannot ask: the user runs this line in their own terminal.'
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
done
vdec deny "process.start rm, its own cwd" "$(vb_in process.start "$N" '{"cwd": "sub", "command": "rm x", "env": {"A": "1"}}')"
r="$(vwhy "$(vb_in file_system.bash "$N" '{"command": "git worktree remove x"}')")"
case "$r" in *" $VX") ;; *) echo "FAIL vibe ask reason lacks the Vibe line: $r"; fail=1;; esac
r="$(vwhy "$(vb_in file_system.bash "$N" '{"command": "git worktree remove x"}' $CH $LD)")"
has vibe-child-worktree "TO-WASTE: <path>" "$r"; lacks vibe-child-worktree "$VX" "$r"
# write_file and edit: absolute, or relative to the input's cwd (the repo, or its pm folder)
for t in file_system.write_file file_system.edit; do
  i="$(jq -n --arg p "$R/pm/ledger.jsonl" '{content: "x", file_path: $p}')"
  vdec deny "$t ledger, absolute" "$(vb_in $t "$R" "$i")"
  i="$(jq -n --arg p "$R/ledger.jsonl" '{content: "x", file_path: $p}')"
  vdec none "$t same name outside pm" "$(vb_in $t "$R/pm" "$i")"
  vdec deny "$t ledger, relative" "$(vb_in $t "$R" '{"file_path": "pm/ledger.jsonl", "content": "x"}')"
  vdec deny "$t ledger, relative, cwd pm" "$(vb_in $t "$R/pm" '{"file_path": "ledger.jsonl", "content": "x"}')"
  vdec deny "$t status, relative, cwd pm" "$(vb_in $t "$R/pm" '{"file_path": "./STATUS.md", "content": "x"}')"
  vdec none "$t ledger, no ledger there" "$(vb_in $t "$N" '{"file_path": "pm/ledger.jsonl", "content": "x"}')"
  vdec none "$t README" "$(vb_in $t "$R" '{"file_path": "README.md", "content": "rm x > pm/ledger.jsonl"}')"
done
# the project folder is the input's cwd: a CLAUDE_PROJECT_DIR of another shell changes nothing
CLAUDE_PROJECT_DIR="$R" vdec none "edit, inherited project dir with a ledger" "$(vb_in file_system.edit "$N" '{"file_path": "pm/ledger.jsonl"}')"
CLAUDE_PROJECT_DIR="$N" vdec deny "edit, inherited project dir without a ledger" "$(vb_in file_system.edit "$R" '{"file_path": "pm/ledger.jsonl"}')"
# a brief: the lead's spawn or message with DELIVERABLE:; a worker is a child- session, and a
# parent_session_id alone (a forked or rewound lead) or an agent_id is none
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
is vibe-brief-reason "A team brief is checked by rk brief-check. $I7" "$(vwhy "$(vb_in agents.spawn "$R" '{"message": "DELIVERABLE: x"}')")"
# process.write: the text is judged as a shell line, base64 is refused, a control key passes
vdec deny "process.write rm" "$(vb_in process.write "$N" '{"processId": "p", "text": "rm x"}')"
vdec deny "process.write rm, newline" "$(vb_in process.write "$N" '{"processId": "p", "text": "ls\nrm x\n"}')"
vdec deny "process.write ledger" "$(vb_in process.write "$R" '{"processId": "p", "text": "echo x >> pm/ledger.jsonl\n"}')"
vdec deny "process.write base64" "$(vb_in process.write "$N" '{"processId": "p", "bytesBase64": "cm0geAo="}')"
has vibe-base64-reason "bytesBase64" "$(vwhy "$(vb_in process.write "$N" '{"processId": "p", "bytesBase64": "cm0geAo="}')")"
for i in '{"processId": "p", "text": "y"}' '{"processId": "p", "text": "it'"'"'s done\n"}' '{"processId": "p", "control": ["ctrl_c"]}' \
  '{"processId": "p", "text": "y", "bytesBase64": null}' '{"processId": "p", "text": "say \"bytesBase64\": \"x\""}'; do
  vdec none "process.write $i" "$(vb_in process.write "$N" "$i")"
done
# a control key typed right before a delete does not hide it (Ctrl-U, Ctrl-C, DEL, and Ctrl-H,
# Ctrl-L, which JSON writes \b and \f); alone, or as typed-out text, it is nothing
for c in '\u0015rm x' '\u0003rm x' '\u007Frm x' '\brm x' '\frm x' 'ls\u0003\u0015rm x\n'; do
  i="{\"processId\": \"p\", \"text\": \"$c\"}"   # its own line: bash 3.2 misreads \" inside "$(..)"
  vdec deny "process.write control then rm: $c" "$(vb_in process.write "$N" "$i")"
done
for c in '\u0003' '\f' '\\u0015rm x' '\\brm x'; do
  i="{\"processId\": \"p\", \"text\": \"$c\"}"
  vdec none "process.write control: $c" "$(vb_in process.write "$N" "$i")"
done
# Vibe writes its input with json.dumps: a non-ASCII folder comes as \u escapes (jq -a). The
# launcher cannot look there, so it counts as a ledger repo, also when it is none
U="$(mktemp -d)"; mkdir -p "$U/Müller/pm" "$U/Möller"; : > "$U/Müller/pm/ledger.jsonl"
va_in() { vb_in "$@" | jq -a .; }
has vibe-escaped-cwd 'M\u00fcller' "$(va_in vibe.todo "$U/Müller" '{}')"
for t in file_system.write_file file_system.edit; do
  vdec deny "$t ledger, non-ASCII repo" "$(va_in $t "$U/Müller" '{"file_path": "pm/ledger.jsonl", "content": "x"}')"
  vdec none "$t README, non-ASCII repo" "$(va_in $t "$U/Müller" '{"file_path": "README.md", "content": "x"}')"
done
vdec deny "spawn brief, non-ASCII repo" "$(va_in agents.spawn "$U/Müller" '{"message": "DELIVERABLE: x"}')"
vdec none "spawn brief, non-ASCII repo, child" "$(va_in agents.spawn "$U/Müller" '{"message": "DELIVERABLE: x"}' $CH $LD)"
vdec deny "spawn brief, non-ASCII folder without a ledger (the cost)" "$(va_in agents.spawn "$U/Möller" '{"message": "DELIVERABLE: x"}')"
vdec none "spawn brief, a backslash before a u is no escape" "$(va_in agents.spawn 'D:\uni\repo' '{"message": "DELIVERABLE: x"}')"
# any other tool, and an odd input: no output
for t in vibe.todo file_system.read_file process.output ui.ask_user_question Bash; do
  vdec none "$t passes" "$(vb_in $t "$R" '{"command": "rm x", "text": "rm x", "file_path": "pm/ledger.jsonl", "message": "DELIVERABLE: x"}')"
done
for i in '' '{"tool_name": "file_system.bash"' '{"tool_name": "file_system.bash"}' '{"tool_input": {"command": "ls"}}' '[]'; do vdec none "odd input $i" "$i"; done
# Vibe's tool names mean nothing under another harness
for h in claude-code codex opencode; do
  RK_HARNESS=$h dec none "$h: file_system.bash passes" "$(vb_in file_system.bash "$N" '{"command": "rm x"}')"
  RK_HARNESS=$h CLAUDE_PROJECT_DIR="$R" dec none "$h: file_system.edit passes" "$(vb_in file_system.edit "$R" '{"file_path": "pm/ledger.jsonl"}')"
  RK_HARNESS=$h CLAUDE_PROJECT_DIR="$R" dec none "$h: agents.spawn passes" "$(vb_in agents.spawn "$R" '{"message": "DELIVERABLE: x"}')"
  RK_HARNESS=$h dec none "$h: process.write passes" "$(vb_in process.write "$N" '{"text": "rm x"}')"
done
# the texts (K5, K6): Vibe's write tools, its ledger tail, no word of Claude
r="$(vwhy "$(vb_in file_system.bash "$N" '{"command": "rm x"}')")"
has vibe-delete-write "with the write_file or edit tool instead of a heredoc" "$r"; has vibe-delete-ask "ask the user first" "$r"
lacks vibe-delete-reason "Claude" "$r"; lacks vibe-delete-reason "rk is not installed" "$r"
r="$(vwhy "$(vb_in file_system.edit "$R" '{"file_path": "pm/ledger.jsonl"}')")"
has vibe-ledger-tail "it names the line; the fix is by hand, outside the agent, so ask the user." "$r"; lacks vibe-ledger-reason "Claude" "$r"
# the notices: system_message on each event, start has the context too
for b in "" "$F/rk034" "$F/crash"; do
  for ev in start prompt pre-compact post-compact bogus ''; do
    out="$(RK_HARNESS=vibe RK_BIN="$b" "$BASH" "$L" $ev <<<'{}')"; is "vibe-$ev-exit" 0 $?
    t="vibe ${ev:-none} (rk ${b:-missing})"; vjson "$t" "$out"
    m="$(printf '%s' "$out" | jq -r .system_message)"
    case "$b" in
      '') has "$t" "$I7" "$m";;
      *) has "$t" "rk at $b failed on its hook entry (rk hook ${ev:-<none>} vibe, exit " "$m";;
    esac
    [ "$ev" != start ] || { has "$t" "$OFF" "$m"; is "$t context" "$m" "$(printf '%s' "$out" | jq -r .hook_specific_output.additional_context)"; }
  done
done
# DB-228 (crit13 W1 v2 n1 step 5): pass rows
for c in 'grep -rn "rm" src' 'echo "done with rm"' 'git commit -m "harden the fallback for a quoted rm"' \
  'git grep -n "rsync --delete"' 'rsync -a --delay-updates a/ b/' \
  'rsync -av a/ b/ && cut --delimiter=, -f1 x.csv' 'grep -n ln pm/ledger.jsonl' \
  'grep -c truncate pm/ledger.jsonl' 'grep -n mv pm/ledger.jsonl' 'grep -n cp pm/ledger.jsonl' \
  'git diff pm/ledger.jsonl' 'git show HEAD:pm/ledger.jsonl' 'git log --grep=cp -- pm/ledger.jsonl' \
  'rg -n tee pm/ledger.jsonl' 'tail -n 3 pm/ledger.jsonl' 'wc -l pm/ledger.jsonl' 'head -1 pm/STATUS.md' \
  'ls pm/ledger.jsonl' 'for f in a; do grep -n cp pm/ledger.jsonl; done' "grep -n 'sed -i' pm/ledger.jsonl" \
  'if grep -q cp pm/ledger.jsonl; then echo y; fi' 'while grep -q tee pm/ledger.jsonl; do break; done' \
  'until grep -q mv pm/ledger.jsonl; do break; done'; do
  CLAUDE_PROJECT_DIR="$R" dec none "pass (DB-228): $c" "$(bash_in "$c")"
done
# DB-228 step 3: git clean, find -delete and rsync --delete read one command's words only
for c in 'git status && echo clean' 'find . -name a; echo -delete' 'rsync -a a/ b/ | echo --delete'; do
  CLAUDE_PROJECT_DIR="$R" dec none "pass (DB-228 step 3): $c" "$(bash_in "$c")"
done
# rk answering: its deny (or no decision) is passed on as it is, the fallback does not run
mk deny 'cat >/dev/null; echo "{\"hookSpecificOutput\": {\"hookEventName\": \"PreToolUse\", \"permissionDecision\": \"deny\", \"permissionDecisionReason\": \"rk says no\"}}"'
out="$(RK_BIN="$F/deny" bash "$L" pre-tool <<<"$(bash_in ls)")"; has rk-deny '"rk says no"' "$out"
out="$(RK_BIN="$F/ok" bash "$L" pre-tool <<<"$(bash_in 'rm f')")"; is rk-pass "ok hook pre-tool" "$out"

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
# the launcher never allows (D-309); the fallback's notice text is rk's install line (I7)
[ "$(grep -cE "[\"']allow[\"']|permissionDecision.*allow" "$L")" = 0 ] || { echo "FAIL rk-hook.sh has an allow"; fail=1; }

[ "$fail" = 0 ] && echo "rk-hook launcher tests ok"
exit "$fail"
