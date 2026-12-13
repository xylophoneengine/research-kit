#!/bin/bash
# research-kit hook launcher (D-421): hooks.json runs it for every hook event,
#   bash rk-hook.sh start|pre-compact|post-compact|prompt|pre-tool   (hook input on stdin)
# It runs `rk hook <event>`, where the rules live (rk's hook module), with the
# first executable file of: $RK_HOOK_BIN (tests only), $RK_BIN, rk on PATH,
# ~/.local/bin/rk (rk.exe on Windows). rk's stdout is passed on only when rk exits 0.
# When rk is missing, too old (no `hook`: exit 2), crashed or got an unknown event, the
# launcher exits 0 with a notice the user sees (start: systemMessage and context;
# post-compact: context, as 0.3.1 without rk; prompt and the rest: a systemMessage),
# and for pre-tool it refuses on its own, by plain text match (D-284, D-297; crude on
# purpose, it only stands in until rk runs again):
#  - Bash, PowerShell: deny rm, rmdir, unlink, srm, rimraf, git rm, git clean,
#    find -delete, Python rmtree / os.remove / os.unlink / os.rmdir, Remove-Item,
#    rsync --del* / --remove-source-files (quoted or escaped too: "rm", r\m); deny a
#    write (>, >>, tee, truncate, sed -i, cp, mv, install, ln, dd of=) onto
#    pm/ledger.jsonl, pm/STATUS.md, pm/inbox.jsonl, pm/viewer-notes.jsonl or
#    pm/stages/<stage>/LEDGER.md; ask on git
#    worktree remove (deny for a subagent: it gets no prompt). A delete's reason has
#    no install line and names no waste.sh path: the helper ships with rk (W5), so
#    only rk knows it (`rk guide waste`); otherwise it is rk's text word for word.
#  - only where a ledger exists (pm/ledger.jsonl in the project folder or a parent up
#    to its git top level, or a linked worktree's main checkout): deny Edit, Write and
#    MultiEdit of those files, and a team brief (Agent or SendMessage with
#    DELIVERABLE:, not from a subagent); these reasons end with the notice.
#  - every other call passes (another tool than these: no output). Off until rk runs:
#    the teammate command rule, the report-name rule, the compaction lines, recall and
#    the kit notice (they need rk).
# bash 3.2 and up; bash builtins only (cat when on PATH): no jq, no Python, no grep.

event="${1:-}"
INSTALL_CMD='"uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address)'
UNTIL='Until then team briefs are refused and the start block and decision pointers are off.'
OFF='Also off until then: the compaction handoff lines, the kit notice, and the teammate command and report-name rules.'

# The hook input, read once (N3). A stdin that stays open and sends nothing ends the
# read after 2 s (DB-197); once a byte has come, the rest is read to its end (crit8 B1).
input=""
if IFS= read -r -d '' -n 1 -t 2 first; then
  if command -v cat >/dev/null 2>&1; then
    input="$first$(cat)"
  else # no cat on PATH: the builtin, one byte per read (slow on a big input)
    IFS= read -r -d '' rest
    input="$first$rest"
  fi
fi

# the rk that runs the hook (N1): the first executable file of the I3 order
exe=rk
case "${OSTYPE:-}" in msys* | cygwin* | win*) exe=rk.exe ;; esac
rk=""
runs() { [ -n "$1" ] && [ -f "$1" ] && [ -x "$1" ] && rk="$1"; }
if ! runs "${RK_HOOK_BIN:-}" && ! runs "${RK_BIN:-}"; then
  oifs="$IFS"
  IFS=:
  set -f
  for d in $PATH; do
    [ -n "$d" ] && runs "$d/$exe" && break
  done
  set +f
  IFS="$oifs"
  [ -n "$rk" ] || runs "${HOME:-}/.local/bin/$exe"
fi

# the harness rk and its inner rk calls run under (D-426, arch4 R5); a user's own wins
export RK_HARNESS="${RK_HARNESS:-claude-code}"

if [ -n "$rk" ]; then
  out="$("$rk" hook "$event" <<<"$input")"
  rc=$?
  if [ "$rc" = 0 ]; then
    [ -z "$out" ] || printf '%s\n' "$out"
    exit 0
  fi
  notice="[research-kit] rk at $rk failed on its hook entry (rk hook ${event:-<none>}, exit $rc): it is older than this plugin, or broken. Run \"uv tool upgrade research-kit\" (or reinstall: $INSTALL_CMD), then start a new session. $UNTIL"
else
  notice="[research-kit] rk is not installed: run $INSTALL_CMD, then start a new session. $UNTIL"
fi

# ---- without a working rk -------------------------------------------------------

esc() { # E = $1 as the inside of a JSON string
  E="${1//\\/\\\\}"
  E="${E//\"/\\\"}"
}

decide() { # decide <deny|ask> <reason>: the PreToolUse decision, then exit 0
  esc "$2"
  printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "%s", "permissionDecisionReason": "%s"}}\n' "$1" "$E"
  exit 0
}

field() { # F = the first "<key>": "<string>" value of the input, JSON escapes kept
  local re="\"$1\"[[:space:]]*:[[:space:]]*\"(([^\"\\\\]|\\\\.)*)\""
  F=""
  if [[ $input =~ $re ]]; then F="${BASH_REMATCH[1]}"; fi
}

kind_of() { # KIND = ledger|notes|record for a path only rk writes (any case), else ''
  local p="${1//\\//}"
  p="${p//\"/}"
  p="${p//\'/}"
  while [[ $p == *//* ]]; do p="${p//\/\///}"; done
  while [[ $p == */./* ]]; do p="${p//\/.\///}"; done
  KIND=""
  shopt -s nocasematch
  case "/$p" in
    */pm/ledger.jsonl | */pm/status.md) KIND=ledger ;;
    */pm/viewer-notes.jsonl | */pm/inbox.jsonl) KIND=notes ;;
    */pm/stages/*/ledger.md) KIND=record ;;
  esac
  shopt -u nocasematch
}

has_ledger() { # has_ledger <folder>: pm/ledger.jsonl there or in a parent up to the git
  # top level, or the folder is a linked worktree whose main checkout holds one
  local d="${1//\\//}" up line g
  [ -n "$d" ] || return 1
  case "$d" in /* | [A-Za-z]:*) ;; *) d="$PWD/$d" ;; esac
  while :; do
    [ -f "$d/pm/ledger.jsonl" ] && return 0
    if [ -f "$d/.git" ]; then
      line=""
      IFS= read -r line <"$d/.git"
      g="${line#gitdir: }"
      g="${g%$'\r'}"
      [ "$g" != "$line" ] || return 1
      case "$g" in /* | [A-Za-z]:*) ;; *) g="$d/$g" ;; esac
      g="${g%/worktrees/*}"
      [ "${g##*/}" = .git ] && [ -f "${g%/.git}/pm/ledger.jsonl" ]
      return
    fi
    [ -e "$d/.git" ] && return 1
    up="${d%/*}"
    { [ -n "$up" ] && [ "$up" != "$d" ]; } || return 1
    d="$up"
  done
}

ledger_here() {
  local at="${CLAUDE_PROJECT_DIR:-}"
  if [ -z "$at" ]; then
    field cwd
    at="$F"
  fi
  has_ledger "$at"
}

SCRATCH=' A scratch copy for a test: copy the whole pm folder into a folder outside the repo (cp -R pm <dir>/). The copy is guarded by its file names too: change it only through rk with --repo <dir>, never by hand.'
guarded() { # G = the reason for a write to a file of kind $1, with the notice
  case "$1" in
    notes) G="pm/viewer-notes.jsonl and pm/inbox.jsonl are written only through rk: rk note add \"<text>\" [--link ID]... --who <your name> (agents add notes, never edit or remove one; read with rk note list), rk inbox [take|dismiss] ... for the inbox. The viewer writes the user's notes and suggestions." ;;
    record) G='pm/stages/<stage>/LEDGER.md is generated and written once by stage-close (rk stage-close <S-n> ...), never by hand: an edit would make it differ from the ledger it records. A correction is a new ledger entry in the current stage (rk add, rk set), not a change to this file.' ;;
    *) G='pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool: rk <add|start|close|drop|shelve|reopen|set|supersede|reref|stage-close|import> ... STATUS.md is regenerated after every write (render rebuilds it). A broken ledger line: run doctor (rk doctor), it names the line; the fix is by hand outside Claude, so ask the user.' ;;
  esac
  G="$G$SCRATCH $notice"
}

TO_WASTE='Deleting is off. Subagent/teammate: put one line per item at column 0 of your report: TO-WASTE: <path> -- <reason>; the lead moves it.'

shell_rules() { # $1: the command (JSON escapes kept)
  local cmd="$1" rest m c w words bs=$'\001'
  # JSON unescape: an escaped backslash first (as \001), so C:\\r stays C:\r
  cmd="${cmd//\\\\/$bs}"
  cmd="${cmd//\\n/ ; }"
  cmd="${cmd//\\r/ }"
  cmd="${cmd//\\t/ }"
  cmd="${cmd//\\\"/\"}"
  cmd="${cmd//$bs/\\}"
  local b='(^|[^[:alnum:]_.-])' e='([[:space:]]|$)'
  local del="${b}(rm|rmdir|unlink|srm|rimraf)$e|${b}git[[:space:]](.*[[:space:]])?clean$e|${b}find[[:space:]](.*[[:space:]])?-delete$e|rmtree|os\\.(remove|unlink|rmdir)|\\.unlink\\(|${b}remove-item$e|${b}rsync[[:space:]](.*[[:space:]])?--(del|remove-source-files)"
  # matched without quotes and backslashes, so "rm", 'rm' and r\m are rm (crit13 m1)
  local plain="${cmd//\"/}"
  plain="${plain//\'/}"
  plain="${plain//\\/}"
  shopt -s nocasematch
  if [[ $plain =~ $del ]]; then
    shopt -u nocasematch
    decide deny "$TO_WASTE Lead: run the research-kit waste helper (bash <the waste.sh rk ships: rk guide waste> <who> \"<reason>\" <path>); it asks the user. Temp/scratchpad files: leave them. If the delete word is only text (a report, a doc, a commit message) and the same command also runs something, split it, or write that file with the Write tool instead of a heredoc. Never rephrase the delete to get around this."
  fi
  shopt -u nocasematch
  # writes onto a file only rk writes: a redirection target, any word after tee or
  # truncate (and sed when it has -i), the last word after cp / mv / install / ln, the
  # of= word of dd
  local redir='>[>|]?[[:space:]]*([^[:space:];&|<>()]+)'
  local copy="${b}(tee|truncate|sed|cp|mv|install|ln|dd)(([[:space:]]+[^[:space:];&|<>()]+)+)"
  local inplace='(^|[[:space:]])(-[[:alpha:]]*i|--in-place)'
  rest="$cmd"
  while [[ $rest =~ $redir ]]; do
    m="${BASH_REMATCH[0]}"
    kind_of "${BASH_REMATCH[1]}"
    if [ -n "$KIND" ]; then guarded "$KIND"; decide deny "$G"; fi
    rest="${rest#*"$m"}"
  done
  rest="$cmd"
  while [[ $rest =~ $copy ]]; do
    m="${BASH_REMATCH[0]}"
    c="${BASH_REMATCH[2]}"
    words="${BASH_REMATCH[3]}"
    case "$c" in
      tee | truncate | dd) ;;
      sed) [[ $words =~ $inplace ]] || words="" ;;
      *) words="${words##*[[:space:]]}" ;;
    esac
    set -f
    for w in $words; do
      if [ "$c" = dd ]; then
        case "$w" in of=*) w="${w#of=}" ;; *) continue ;; esac
      fi
      kind_of "$w"
      if [ -n "$KIND" ]; then set +f; guarded "$KIND"; decide deny "$G"; fi
    done
    set +f
    rest="${rest#*"$m"}"
  done
  local wt="${b}git[[:space:]](.*[[:space:]])?worktree[[:space:]]+remove$e"
  if [[ $cmd =~ $wt ]]; then
    if [ -n "$agent" ]; then
      decide deny "git worktree remove: a teammate/subagent gets no prompt, so it is denied. $TO_WASTE"
    fi
    decide ask "git worktree remove deletes the worktree folder and the ignored files in it; rk is not running, so the guard cannot say more. Approve it only if nothing there is needed."
  fi
}

pre_tool() {
  local ag='"agent_id"[[:space:]]*:[[:space:]]*"[^"]'
  agent=""
  if [[ $input =~ $ag ]]; then agent=1; fi
  field tool_name
  case "$F" in
    Edit | Write | MultiEdit)
      field file_path
      kind_of "$F"
      if [ -n "$KIND" ] && ledger_here; then guarded "$KIND"; decide deny "$G"; fi
      ;;
    Agent | SendMessage)
      if [[ $input == *DELIVERABLE:* ]] && [ -z "$agent" ] && ledger_here; then
        decide deny "A team brief is checked by rk brief-check. $notice"
      fi
      ;;
    Bash | PowerShell | '') # none named: the 0.3.1 guard rows send none
      field command
      shell_rules "$F"
      ;;
    *) ;; # AskUserQuestion and any other tool pass (arch4 I5)
  esac
}

case "$event" in
  pre-tool) pre_tool ;;
  start)
    esc "$notice $OFF"
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "%s"}}\n' "$E" "$E"
    ;;
  post-compact)
    printf '%s\n%s\n' "[surviving-compaction] Context was just compacted and rk does not run, so no handoff file was looked up. Treat statements in the summary about running agents, running commands and uncommitted work as unverified; check them before acting." "$notice"
    ;;
  pre-compact) printf '%s\n' "$notice" ;;
  *)
    esc "$notice"
    printf '{"systemMessage": "%s"}\n' "$E"
    ;;
esac
exit 0
