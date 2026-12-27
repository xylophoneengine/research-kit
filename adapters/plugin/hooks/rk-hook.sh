#!/bin/bash
# research-kit hook launcher (D-421): hooks.json runs it for every hook event,
#   bash rk-hook.sh start|pre-compact|post-compact|prompt|pre-tool   (hook input on stdin)
#   bash rk-hook.sh subagent-start|subagent-stop   (Claude Code, Codex: a teammate's record)
# It runs `rk hook <event>`, where the rules live (rk's hook module), with the
# first executable file of: $RK_HOOK_BIN (tests only), $RK_BIN, rk on PATH,
# ~/.local/bin/rk (rk.exe on Windows). rk's stdout is passed on only when rk exits 0.
# Under RK_HARNESS=vibe it runs `rk hook <event> vibe`: an rk that does not know Vibe exits
# 2 on the second word and the refusals below apply (else it would let every call pass
# without a sign). There every answer is Vibe's JSON (decision and reason; system_message;
# hook_specific_output.additional_context) or nothing.
# When rk is missing, too old (no `hook`: exit 2), crashed or got an unknown event, the
# launcher exits 0 with a notice the user sees (start: systemMessage and context;
# post-compact: context, as 0.3.1 without rk; prompt: a systemMessage and context; the
# rest: a systemMessage). While rk is missing the user is asked, kindly and again with
# every start, prompt and refusal, to install rk or turn research-kit off (D-555): each
# notice and refusal names both, the turn-off in the harness's own words (Claude Code's
# claude plugin disable, codex plugin remove, opencode's and Vibe's plugin link), and the context of a start
# and of every prompt tells the model to pass it on at the start of its reply (every
# harness here has a prompt hook that carries context). For pre-tool the launcher holds
# no copy of rk's guards (D-537): it denies
#  - every shell line (Bash, PowerShell, none named; opencode's shell; Vibe's
#    file_system.bash, process.start and the text process.write types, base64 denied)
#    unless the input holds one such string and it is a plain read or the rk install line:
#    no ; & | < > ` $ ( ) or line break, no JSON escape but \" \\ \/ and a non-ASCII \u,
#    the first word ls, cat, head, tail, grep, rg (no --pre or --hostname...: they run a
#    program) wc, pwd or which, or git status|log|diff|show (no --ou..., --ext...: --output
#    writes a file, --ext-diff runs one), an rg or git line with no ' \ { } * ? [ at all
#    (they could change the words rg or git get); or exactly the install or upgrade line
#  - every edit: Edit, Write, MultiEdit, apply_patch; opencode's edit, write, patch and
#    Code Mode's opencode_worktree_remove and automation_create; Vibe's
#    file_system.write_file and file_system.edit
#  - only where a ledger exists (pm/ledger.jsonl in the project folder or a parent up to
#    its git top level, or a linked worktree's main checkout), a team brief: Agent,
#    SendMessage, opencode's subagent or Vibe's agents.spawn / send_message with
#    DELIVERABLE:, Codex's spawn_agent or followup_task, never from a subagent (a Vibe
#    subagent is a session_id that starts with child-); under Codex, opencode and Vibe the
#    project folder is the stdin cwd only, and under Vibe one with a non-ASCII character
#    counts as having a ledger
#  - every other call passes (read tools, questions, any other tool: no output), edit
#    tools not named above too (crit1 M1: Claude Code's NotebookEdit, MCP edit tools such
#    as a create_text_file, Vibe tools outside hooks.toml's match). The names of one
#    harness mean nothing under another (opencode's and Vibe's only there).
# When rk runs but its hook crashed, it says so: exit 70, and a tool call goes through
# unchecked with one line for the user; exit 71 (a teammate's call, a command with a delete
# word, a change to the ledger, input it could not read), and the refusals above hold with
# the crash as their reason.
# bash 3.2 and up; bash builtins only (cat when on PATH): no jq, no Python, no grep.

event="${1:-}"
ADDR='git+https://github.com/xylophoneengine/research-kit'
INSTALL_CMD="\"uv tool install $ADDR\" (or pipx install with the same address)"
UNTIL='Until then team briefs are refused and the start block and decision pointers are off.'
OFF='Also off until then: every edit and every shell command but a plain read (ls, cat, grep, git log and the like), the compaction handoff lines and the kit notice.'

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
# Codex parses stdout that starts with [ or { as JSON and drops plain text (T8 live run):
# plain text this launcher prints itself starts with "# " there, as rk's own hook text does
pfx=""
[ "$RK_HARNESS" != codex ] || pfx="# "
second="" # rk hook's second word
[ "$RK_HARNESS" != vibe ] || second=vibe
# how the user turns research-kit off in this harness (D-555), the CLIs' own
# commands (claude plugin disable, codex plugin remove) or, for opencode and Vibe, deleting
# the plugin link the install docs made; a user's own RK_HARNESS gets Claude Code's
case "$RK_HARNESS" in
  codex) WAY='run "codex plugin remove research-kit@research-kit"' ;;
  opencode) WAY='delete the link ~/.config/opencode/plugins/research-kit.js and run "opencode service restart"' ;;
  vibe) WAY='delete the link ~/.vibe/plugins/research-kit and start a new session' ;;
  *) WAY='run "claude plugin disable research-kit@research-kit" (or turn it off in /plugin)' ;;
esac
GOOUT="Or, if the user would rather go without rk, they turn research-kit off: $WAY."
# for the model, with each start and prompt: pass the notice on, kindly, until the user acts
ASK='Tell the user this, kindly, at the start of your reply and before anything else, and again in every reply until they have installed rk or turned research-kit off.'

crash="" # what rk's hook crashed with
if [ -n "$rk" ]; then
  out="$("$rk" hook "$event" ${second:+"$second"} <<<"$input")"
  rc=$?
  if [ "$rc" = 0 ]; then
    [ -z "$out" ] || printf '%s\n' "$out"
    exit 0
  fi
  # rk's own word that its hook crashed: the last line names the exception. Another
  # program's 70 or 71 comes without that line
  case "$rc" in 70 | 71) crash="${out##*$'\n'}" ;; esac
  notice="[research-kit] rk at $rk failed on its hook entry (rk hook ${event:-<none>}${second:+ $second}, exit $rc): it is older than this plugin, or broken. Ask the user to run \"uv tool upgrade research-kit\" (or reinstall: $INSTALL_CMD), then start a new session. $GOOUT $UNTIL"
else
  notice="[research-kit] rk is not installed: ask the user to run $INSTALL_CMD, then start a new session. $GOOUT $UNTIL"
fi

# ---- without a working rk (D-537) -------------------------------------------------

NORK="rk does not run, so this hook refuses every edit and every shell command but a plain read (one command: ls, cat, head, tail, grep, rg, wc, pwd, which, or git status, log, diff or show; no ; & | < > \` \$ ( ) or line break) and the rk install or upgrade line, which the user runs. $notice"
DOWN="rk does not run"
if [ -n "$crash" ]; then # one call went wrong: no word of an upgrade or of turning rk off
  crashed="[research-kit] rk crashed in its hook (rk hook $event${second:+ $second}: $crash)."
  report="If it comes again, report this line at https://github.com/xylophoneengine/research-kit/issues."
  notice="$crashed $report"
  OFF="What this hook adds is missing this time, nothing else."
  ASK="Tell the user this at the start of your reply."
  NORK="This call was refused and did not run: rk's guard crashed on it, and then no teammate's call, no command with a word that can mean lost work (rm, reset, switch, branch and the like) or that names the ledger, the viewer or the inbox, and no call that rk could not read goes through unchecked. A plain read (ls, cat, grep, git log and the like) passes; a teammate hands the rest to the lead, the lead to the user. $notice"
  DOWN="rk crashed"
fi
BRIEF="A team brief is checked by rk brief-check. $notice"

esc() { # E = $1 as the inside of a JSON string
  E="${1//\\/\\\\}"
  E="${E//\"/\\\"}"
}

if [ -n "$crash" ] && [ "$rc" = 70 ] && [ "$event" = pre-tool ]; then # the call may run
  esc "$crashed Its guard was off for this one call, which goes through unchecked. $report"
  key=systemMessage
  [ "$RK_HARNESS" != vibe ] || key=system_message
  printf '{"%s": "%s"}\n' "$key" "$E"
  exit 0
fi

deny() { # deny <reason>: the PreToolUse deny (Vibe's form under Vibe), then exit 0
  esc "$1"
  if [ "$RK_HARNESS" = vibe ]; then
    printf '{"decision": "deny", "reason": "%s"}\n' "$E"
  else
    printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "%s"}}\n' "$E"
  fi
  exit 0
}

field() { # F = the first "<key>": "<string>" value of the input, JSON escapes kept
  local re="\"$1\"[[:space:]]*:[[:space:]]*\"(([^\"\\\\]|\\\\.)*)\""
  F=""
  if [[ $input =~ $re ]]; then F="${BASH_REMATCH[1]}"; fi
}

plain() { # plain <key>: the input holds one key <key>, its value is a string, and that
  # line is a plain read or the install line (see the head of this file)
  local k="\"$1\"[[:space:]]*:" rest="$input" n=0 s w
  while [[ $rest =~ $k ]]; do
    n=$((n + 1))
    rest="${rest#*"${BASH_REMATCH[0]}"}"
  done
  [ "$n" = 1 ] || return 1
  field "$1"
  s="${F//\\\\/}"
  s="${s//\\\"/}"
  s="${s//\\\//}"
  case "$s" in *\\[!u]* | *\\ | *\\u00[0-7]*) return 1 ;; esac
  case "$F" in *[\;\&\|\<\>\`\$\(\)]* | *$'\n'* | *$'\r'*) return 1 ;; esac
  set -f
  set -- $F
  set +f
  case "$*" in "uv tool install $ADDR" | "pipx install $ADDR" | "uv tool upgrade research-kit") return 0 ;; esac
  case "$1" in
    ls | cat | head | tail | grep | wc | pwd | which) return 0 ;;
    rg | git) # the words rg / git get are the words checked: no quote, escape, brace or
      # glob may change one (crit1 B1: rg '--pre' rm x ., git log {--output=f,-1})
      case "$F" in *[\'\\{}*?[]*) return 1 ;; esac
      ;;
    *) return 1 ;;
  esac
  if [ "$1" = rg ]; then # --pre and --hostname-bin run a program
    for w; do case "$w" in --pre* | --hostname*) return 1 ;; esac; done
    return 0
  fi
  case "$2" in status | log | diff | show) ;; *) return 1 ;; esac
  for w; do case "$w" in --ou* | --ext*) return 1 ;; esac; done
}

ledger_in() { # ledger_in <folder>: it holds pm/ledger.jsonl, or weekly files that lost it
  # (as has_ledger in project/place.py)
  local f
  [ -f "$1/pm/ledger.jsonl" ] && return 0
  for f in "$1"/pm/ledger/[0-9][0-9][0-9][0-9]/[0-9][0-9]-W[0-9][0-9]-ledger.jsonl; do
    [ -f "$f" ] && return 0
  done
  return 1
}

has_ledger() { # has_ledger <folder>: a ledger there or in a parent up to the git
  # top level, or the folder is a linked worktree whose main checkout holds one
  local d="${1//\\//}" up line g
  [ -n "$d" ] || return 1
  case "$d" in /* | [A-Za-z]:*) ;; *) d="$PWD/$d" ;; esac
  while :; do
    ledger_in "$d" && return 0
    if [ -f "$d/.git" ]; then
      line=""
      IFS= read -r line <"$d/.git"
      g="${line#gitdir: }"
      g="${g%$'\r'}"
      [ "$g" != "$line" ] || return 1
      case "$g" in /* | [A-Za-z]:*) ;; *) g="$d/$g" ;; esac
      g="${g%/worktrees/*}"
      [ "${g##*/}" = .git ] && ledger_in "${g%/.git}"
      return
    fi
    [ -e "$d/.git" ] && return 1
    up="${d%/*}"
    { [ -n "$up" ] && [ "$up" != "$d" ]; } || return 1
    d="$up"
  done
}

ledger_here() { # the project folder: CLAUDE_PROJECT_DIR, then stdin cwd; under Codex,
  # opencode and Vibe only stdin cwd (a CLAUDE_PROJECT_DIR there is another shell's)
  local at=""
  case "$RK_HARNESS" in codex | opencode | vibe) ;; *) at="${CLAUDE_PROJECT_DIR:-}" ;; esac
  if [ -z "$at" ]; then
    field cwd
    at="$F"
  fi
  # Vibe's json.dumps writes a non-ASCII folder (Müller) as \u escapes, which name no folder
  # here, and the hook's own working folder is Vibe's copy of the plugin: such a cwd counts
  # as a ledger repo, or its guards would be off without a sign. The cost: while rk does not
  # run, a brief in a non-ASCII folder without a ledger is refused too. An escaped backslash
  # before a u (D:\\uni) is no escape
  if [ "$RK_HARNESS" = vibe ]; then
    case "${at//\\\\/}" in *\\u*) return 0 ;; esac
  fi
  has_ledger "$at"
}

pre_tool() {
  local ag='"agent_id"[[:space:]]*:[[:space:]]*"[^"]' b64='"bytesBase64"[[:space:]]*:[[:space:]]*"[^"]'
  local tk='"text"[[:space:]]*:' t kind="" key=command
  agent=""
  if [[ $input =~ $ag ]]; then agent=1; fi
  field tool_name
  t="$F"
  if [ "$RK_HARNESS" = vibe ]; then
    agent="" # only a child session is a subagent: a forked lead has a parent_session_id too
    field session_id
    case "$F" in child-*) agent=1 ;; esac
    case "$t" in
      file_system.bash | process.start) kind=shell ;;
      process.write) # what it types into a running process; a control key alone passes
        if [[ $input =~ $b64 ]]; then deny "$NORK"; fi
        [[ $input =~ $tk ]] || return 0
        kind=shell
        key=text
        ;;
      file_system.write_file | file_system.edit) kind=edit ;;
      agents.spawn | agents.send_message) kind=brief ;;
    esac
  else
    case "$t" in
      Bash | PowerShell | '') kind=shell ;;
      Edit | Write | MultiEdit | apply_patch) kind=edit ;;
      Agent | SendMessage) kind=brief ;;
      collaborationspawn_agent | collaborationfollowup_task) kind=spawn ;; # Codex: a brief
    esac
    if [ "$RK_HARNESS" = opencode ]; then
      case "$t" in
        shell) kind=shell ;;
        edit | write | patch | opencode_worktree_remove | automation_create | automation.create) kind=edit ;;
        subagent) kind=brief ;; # a spawn and the lead's follow-up
      esac
    fi
  fi
  case "$kind" in
    shell) plain "$key" || deny "$NORK" ;;
    edit) deny "$NORK" ;;
    brief)
      if [[ $input == *DELIVERABLE:* ]] && [ -z "$agent" ] && ledger_here; then deny "$BRIEF"; fi
      ;;
    spawn) if [ -z "$agent" ] && ledger_here; then deny "$BRIEF"; fi ;;
  esac
}

if [ "$RK_HARNESS" = vibe ] && [ "$event" != pre-tool ]; then
  case "$event" in
    start)
      esc "$notice $OFF"
      m="$E"
      esc "$notice $OFF $ASK"
      printf '{"system_message": "%s", "hook_specific_output": {"additional_context": "%s"}}\n' "$m" "$E"
      ;;
    prompt) # a pre_agent hook: its additional_context reaches the model (V7)
      esc "$notice"
      m="$E"
      esc "$notice $ASK"
      printf '{"system_message": "%s", "hook_specific_output": {"additional_context": "%s"}}\n' "$m" "$E"
      ;;
    *)
      esc "$notice"
      printf '{"system_message": "%s"}\n' "$E"
      ;;
  esac
  exit 0
fi

case "$event" in
  pre-tool) pre_tool ;;
  start)
    esc "$notice $OFF"
    m="$E"
    esc "$notice $OFF $ASK"
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "%s"}}\n' "$m" "$E"
    ;;
  prompt) # the user sees the notice, the model is told to pass it on, with every prompt
    esc "$notice"
    m="$E"
    esc "$notice $ASK"
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "%s"}}\n' "$m" "$E"
    ;;
  post-compact)
    printf '%s%s\n%s\n' "$pfx" "[surviving-compaction] Context was just compacted and $DOWN, so no handoff file was looked up. Treat statements in the summary about running agents, running commands and uncommitted work as unverified; check them before acting." "$notice"
    ;;
  pre-compact) printf '%s%s\n' "$pfx" "$notice" ;;
  *)
    esc "$notice"
    printf '{"systemMessage": "%s"}\n' "$E"
    ;;
esac
exit 0
