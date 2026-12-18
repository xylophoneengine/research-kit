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
# post-compact: context, as 0.3.1 without rk; prompt and the rest: a systemMessage),
# and for pre-tool it refuses on its own, by plain text match (D-284, D-297; crude on
# purpose, it only stands in until rk runs again):
#  - Bash, PowerShell: deny rm, rmdir, unlink, srm, rimraf, git rm, git clean,
#    find -delete, Python rmtree / os.remove / os.unlink / os.rmdir, Remove-Item,
#    rsync --del / --delete* / --remove-source-files (escaped too: r\m); deny a write
#    (>, >>, tee, truncate, sed -i, cp, mv, install, ln, dd of=) onto
#    pm/ledger.jsonl, pm/STATUS.md, pm/inbox.jsonl, pm/viewer-notes.jsonl or
#    pm/stages/<stage>/LEDGER.md. A quoted "rm" and those writer words count in any
#    command part (split at ; & | ( ) `) that does not start with a plain read: grep,
#    rg, cat, head, tail, wc, ls, git grep / log / diff / show (D-464); ask on git
#    worktree remove (deny for a subagent: it gets no prompt). A delete's reason has
#    no install line and names no waste.sh path: the helper ships with rk (W5), so
#    only rk knows it (`rk guide waste`); otherwise it is rk's text word for word.
#  - only where a ledger exists (pm/ledger.jsonl in the project folder or a parent up
#    to its git top level, or a linked worktree's main checkout): deny Edit, Write and
#    MultiEdit of those files, and a team brief (Agent or SendMessage with
#    DELIVERABLE:, not from a subagent); these reasons end with the notice.
#  - under RK_HARNESS=codex also: deny an apply_patch (or a shell line running it) with a
#    Delete File header, or a header naming one of those files where a ledger is (a
#    relative one read from stdin cwd and tool_input.workdir; when the line has a cd,
#    pushd or env -C / --chdir anywhere, by its file name); deny a spawn_agent or
#    followup_task (a brief) where a ledger is; an ask is a deny with rk's Codex line;
#    the project folder is the stdin cwd only.
#  - under RK_HARNESS=opencode: its shell is the Bash rules; edit and write read the key
#    path (not file_path); a subagent with DELIVERABLE: is a brief (deny where a ledger
#    is, not from a child); a patch gets the patch rules over the whole input (its field
#    is unknown); an ask stays an ask (opencode prompts); the project folder is the
#    stdin cwd only.
#  - under RK_HARNESS=vibe (Mistral Vibe, W6): file_system.bash and process.start are the
#    Bash rules, and so is the text process.write types into a running process (its
#    bytesBase64 is denied unread, a control key passes); file_system.write_file and
#    file_system.edit are Write and Edit, a relative file_path read from the stdin cwd (no
#    .. resolved); agents.spawn and agents.send_message with DELIVERABLE: are a brief; a
#    subagent is a session_id that starts with child-, nothing else; an ask is a deny with
#    rk's Vibe line; the project folder is the stdin cwd only, and one with a non-ASCII
#    character counts as having a ledger.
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
# Codex parses stdout that starts with [ or { as JSON and drops plain text (T8 live run):
# plain text this launcher prints itself starts with "# " there, as rk's own hook text does
pfx=""
[ "$RK_HARNESS" != codex ] || pfx="# "
second="" # rk hook's second word
[ "$RK_HARNESS" != vibe ] || second=vibe

if [ -n "$rk" ]; then
  out="$("$rk" hook "$event" ${second:+"$second"} <<<"$input")"
  rc=$?
  if [ "$rc" = 0 ]; then
    [ -z "$out" ] || printf '%s\n' "$out"
    exit 0
  fi
  notice="[research-kit] rk at $rk failed on its hook entry (rk hook ${event:-<none>}${second:+ $second}, exit $rc): it is older than this plugin, or broken. Run \"uv tool upgrade research-kit\" (or reinstall: $INSTALL_CMD), then start a new session. $UNTIL"
else
  notice="[research-kit] rk is not installed: run $INSTALL_CMD, then start a new session. $UNTIL"
fi

# ---- without a working rk -------------------------------------------------------

esc() { # E = $1 as the inside of a JSON string
  E="${1//\\/\\\\}"
  E="${E//\"/\\\"}"
}

decide() { # decide <deny|ask> <reason>: the PreToolUse decision, then exit 0; Codex and
  # Vibe have no prompt, so there an ask is a deny with rk's line (hook.CODEX_ASK, VIBE_ASK)
  local d="$1" r="$2"
  if [ "$d" = ask ] && [ "$RK_HARNESS" = codex ]; then
    d=deny
    r="$r Codex cannot ask: the user runs this line in their own terminal."
  fi
  if [ "$RK_HARNESS" = vibe ]; then
    [ "$d" = deny ] || r="$r Vibe hooks cannot ask: the user runs this line in their own terminal."
    esc "$r"
    printf '{"decision": "deny", "reason": "%s"}\n' "$E"
    exit 0
  fi
  esc "$r"
  printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "%s", "permissionDecisionReason": "%s"}}\n' "$d" "$E"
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
  p="${p//\`/}"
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

SCRATCH=' A scratch copy for a test: copy the whole pm folder into a folder outside the repo (cp -R pm <dir>/). The copy is guarded by its file names too: change it only through rk with --repo <dir>, never by hand.'
# the last sentence of the ledger-file reason, by harness (DB-251): rk's own text
FIX_TAIL='the fix is by hand outside Claude, so ask the user.'
[ "$RK_HARNESS" != opencode ] || FIX_TAIL='the fix is by hand, outside the agent, so ask the user.'
[ "$RK_HARNESS" != codex ] || FIX_TAIL='the fix is by hand, outside the agent: ask the user first (numbered options).'
guarded() { # G = the reason for a write to a file of kind $1, with the notice
  case "$1" in
    notes) G="pm/viewer-notes.jsonl and pm/inbox.jsonl are written only through rk: rk note add \"<text>\" [--link ID]... --who <your name> (agents add notes, never edit or remove one; read with rk note list), rk inbox [take|dismiss] ... for the inbox. The viewer writes the user's notes and suggestions." ;;
    record) G='pm/stages/<stage>/LEDGER.md is generated and written once by stage-close (rk stage-close <S-n> ...), never by hand: an edit would make it differ from the ledger it records. A correction is a new ledger entry in the current stage (rk add, rk set), not a change to this file.' ;;
    *) G='pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool: rk <add|start|close|drop|shelve|reopen|set|supersede|reref|stage-close|import> ... STATUS.md is regenerated after every write (render rebuilds it). A broken ledger line: run doctor (rk doctor), it names the line; '"$FIX_TAIL" ;;
  esac
  G="$G$SCRATCH $notice"
}

TO_WASTE='Deleting is off. Subagent/teammate: put one line per item at column 0 of your report: TO-WASTE: <path> -- <reason>; the lead moves it.'
# Codex has no prompt for the waste helper's yes: the lead asks first (C16, D-460)
DEL_ASK='it asks the user.'
DEL_WRITE='the Write tool'
[ "$RK_HARNESS" != codex ] || DEL_ASK='ask the user first (numbered options), then run it.'
[ "$RK_HARNESS" != codex ] || DEL_WRITE='apply_patch'
[ "$RK_HARNESS" != opencode ] || DEL_WRITE='the write or edit tool'
if [ "$RK_HARNESS" = vibe ]; then # no prompt either: the lead asks first
  FIX_TAIL='the fix is by hand, outside the agent, so ask the user.'
  DEL_ASK='ask the user first (the ask_user_question tool), then run it.'
  DEL_WRITE='the write_file or edit tool'
fi
DEL_WHY="$TO_WASTE Lead: run the research-kit waste helper (bash <the waste.sh rk ships: rk guide waste> <who> \"<reason>\" <path>); $DEL_ASK Temp/scratchpad files: leave them. If the delete word is only text (a report, a doc, a commit message) and the same command also runs something, split it, or write that file with $DEL_WRITE instead of a heredoc. Never rephrase the delete to get around this."

unescape() { # U = the JSON string $1 unescaped: an escaped backslash first (as \001), so
  # C:\\r stays C:\r; a newline becomes " ; "
  local bs=$'\001'
  U="${1//\\\\/$bs}"
  U="${U//\\n/ ; }"
  U="${U//\\r/ }"
  U="${U//\\t/ }"
  U="${U//\\\"/\"}"
  U="${U//$bs/\\}"
}

patch_rules() { # $1: an apply_patch text (JSON escapes kept); $2 set: the shell line
  # has a cd. A Delete File header is a delete wherever it points; a header path
  # only rk writes is a write, where a ledger is. A relative path is read from stdin cwd
  # and from tool_input.workdir; after a cd any relative path counts whose file name is
  # one only rk writes (the launcher does not follow the cd)
  local rest kind p cwd wd
  local head='(^| ; )[[:blank:]]*\*\*\* (Add File|Update File|Delete File|Move to): (.*)'
  field cwd
  cwd="$F"
  field workdir
  wd="$F"
  case "$wd" in '' | /* | [A-Za-z]:*) ;; *) wd="$cwd/$wd" ;; esac
  unescape "$1"
  rest="$U"
  # a header line was split off by the unescape: its path ends at the next " ; "
  # ponytail: a NBSP-padded header is not seen (rk's hook sees it); nor is .. resolved
  while [[ $rest =~ $head ]]; do
    kind="${BASH_REMATCH[2]}"
    rest="${BASH_REMATCH[3]}"
    p="${rest%% ; *}"
    rest="${rest#"$p"}"
    while [[ $p == *[[:space:]] ]]; do p="${p%?}"; done
    kind_of "$p"
    case "$p" in
      /* | [A-Za-z]:* | \\*) ;;
      *)
        [ -n "$KIND" ] || kind_of "$cwd/$p"
        [ -n "$KIND" ] || [ -z "$wd" ] || kind_of "$wd/$p"
        if [ -z "$KIND" ] && [ -n "${2:-}" ]; then
          kind_of "pm/${p##*[/\\]}"
          [ -n "$KIND" ] || kind_of "pm/stages/s/${p##*[/\\]}"
        fi
        ;;
    esac
    if [ -n "$KIND" ] && ledger_here; then guarded "$KIND"; decide deny "$G"; fi
    if [ "$kind" = "Delete File" ]; then decide deny "$DEL_WHY"; fi
  done
}

shell_rules() { # $1: the command (JSON escapes kept)
  local cmd rest m c w words part parts s ap='(^|[^[:alnum:]_])apply[_-]?patch([^[:alnum:]_]|$)'
  unescape "$1"
  cmd="$U"
  local b='(^|[^[:alnum:]_.-])' e='([[:space:]]|$)'
  local chdir="${b}(cd|pushd)([^[:alnum:]_.-]|$)|${b}env[[:space:]](.*[[:space:]])?(-[^-[:space:]]*[CS]|--[cs])"
  # Codex may run apply_patch through the shell (a heredoc): the patch checks first,
  # told when the whole line (quotes and backslashes off) has a cd or pushd word, or
  # GNU env's -C / --chdir (-C in a short option cluster, a --c prefix; -S can carry it)
  if [ "$RK_HARNESS" = codex ] && [[ $cmd =~ $ap ]]; then
    s="${cmd//\\/}"
    s="${s//\"/}"
    s="${s//\'/}"
    m=""
    if [[ $s =~ $chdir ]]; then m=cd; fi
    patch_rules "$1" "$m"
  fi
  local del="${b}(rm|rmdir|unlink|srm|rimraf)$e|${b}git[[:space:]]([^;&|]*[[:space:]])?clean$e|${b}find[[:space:]]([^;&|]*[[:space:]])?-delete$e|rmtree|os\\.(remove|unlink|rmdir)|\\.unlink\\(|${b}remove-item$e|${b}rsync[[:space:]]([^;&|]*[[:space:]])?--(del|delete[[:alnum:]-]*|remove-source-files)([[:space:]=]|$)"
  # matched without backslashes, so r\m is rm
  local plain="${cmd//\\/}"
  shopt -s nocasematch
  if [[ $plain =~ $del ]]; then
    shopt -u nocasematch
    decide deny "$DEL_WHY"
  fi
  shopt -u nocasematch
  # D-464, per command part (split at ; & | ( ) and backtick, so && and || too; past
  # the keywords if while until do then else elif ! {), unless the part starts with a
  # plain read: a quoted "rm" or 'rm' word is a delete (I2; a quoted rm inside a
  # message passes, DB-228), and a write onto a file only rk writes is any word after
  # tee or truncate (sed only with -i), the last word after cp / mv / install / ln,
  # the of= word of dd
  local qrm="${b}[\"']+(rm|rmdir|unlink|srm|rimraf)[\"']*$e"
  local copy="${b}(tee|truncate|sed|cp|mv|install|ln|dd)(([[:space:]]+[^[:space:]<>]+)+)"
  local inplace='(^|[[:space:]])(-[[:alpha:]]*i|--in-place)'
  local reads='^(grep|rg|cat|head|tail|wc|ls|git[[:space:]]+(grep|log|diff|show))([[:space:]]|$)'
  local kw='^(if|while|until|do|then|else|elif|!|\{)[[:space:]]+' nl=$'\n'
  parts="$cmd"
  for s in ';' '&' '|' '(' ')' '`'; do parts="${parts//"$s"/$nl}"; done
  parts="$parts$nl"
  while [ -n "$parts" ]; do
    part="${parts%%"$nl"*}"
    parts="${parts#*"$nl"}"
    part="${part#"${part%%[![:space:]]*}"}"
    while [[ $part =~ $kw ]]; do part="${part#"${BASH_REMATCH[0]}"}"; done
    [[ $part =~ $reads ]] && continue
    shopt -s nocasematch
    if [[ ${part//\\/} =~ $qrm ]]; then
      shopt -u nocasematch
      decide deny "$DEL_WHY"
    fi
    shopt -u nocasematch
    rest="$part"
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
  done
  # a redirection target onto a file only rk writes, anywhere
  local redir='>[>|]?[[:space:]]*([^[:space:];&|<>()]+)'
  rest="$cmd"
  while [[ $rest =~ $redir ]]; do
    m="${BASH_REMATCH[0]}"
    kind_of "${BASH_REMATCH[1]}"
    if [ -n "$KIND" ]; then guarded "$KIND"; decide deny "$G"; fi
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

vibe_tool() { # pre_tool under Vibe: its tool names, and only those, onto the rules above
  local p bs=$'\001' b64='"bytesBase64"[[:space:]]*:[[:space:]]*"[^"]'
  agent="" # only a child session is a subagent: a forked lead has a parent_session_id too
  field session_id
  case "$F" in child-*) agent=1 ;; esac
  field tool_name
  case "$F" in
    file_system.bash | process.start)
      field command
      shell_rules "$F"
      ;;
    process.write)
      if [[ $input =~ $b64 ]]; then
        decide deny "process.write with bytesBase64: rk does not run, so nothing can read what it types. Send it as text. $notice"
      fi
      field text
      # a control key right before a word (Ctrl-U, then rm x) is no part of it: a space. JSON
      # writes \b, \f or \u00XX; an escaped backslash stands aside meanwhile, as in unescape
      p="${F//\\\\/$bs}"
      p="${p//\\[bf]/ }"
      p="${p//\\u00[01][[:xdigit:]]/ }"
      p="${p//\\u007[fF]/ }"
      shell_rules "${p//$bs/\\\\}"
      ;;
    file_system.write_file | file_system.edit)
      field file_path
      p="$F"
      kind_of "$p"
      case "$p" in
        /* | [A-Za-z]:* | \\*) ;;
        *)
          field cwd
          [ -n "$KIND" ] || kind_of "$F/$p"
          ;;
      esac
      if [ -n "$KIND" ] && ledger_here; then guarded "$KIND"; decide deny "$G"; fi
      ;;
    agents.spawn | agents.send_message)
      if [[ $input == *DELIVERABLE:* ]] && [ -z "$agent" ] && ledger_here; then
        decide deny "A team brief is checked by rk brief-check. $notice"
      fi
      ;;
  esac
}

pre_tool() {
  local ag='"agent_id"[[:space:]]*:[[:space:]]*"[^"]'
  agent=""
  if [[ $input =~ $ag ]]; then agent=1; fi
  if [ "$RK_HARNESS" = vibe ]; then
    vibe_tool
    return
  fi
  field tool_name
  local pathkey=file_path
  if [ "$RK_HARNESS" = opencode ]; then # opencode's tools take Claude Code's rules
    case "$F" in
      shell) F=Bash ;;
      edit | write) F=Edit; pathkey=path ;;
      subagent) F=Agent ;; # a spawn and the lead's follow-up
      patch) F=opencode-patch ;;
    esac
  fi
  case "$F" in
    Edit | Write | MultiEdit)
      field "$pathkey"
      kind_of "$F"
      if [ -n "$KIND" ] && ledger_here; then guarded "$KIND"; decide deny "$G"; fi
      ;;
    Agent | SendMessage)
      if [[ $input == *DELIVERABLE:* ]] && [ -z "$agent" ] && ledger_here; then
        decide deny "A team brief is checked by rk brief-check. $notice"
      fi
      ;;
    collaborationspawn_agent | collaborationfollowup_task) # Codex: a spawn or follow-up is a brief
      if [ -z "$agent" ] && ledger_here; then
        decide deny "A team brief is checked by rk brief-check. $notice"
      fi
      ;;
    apply_patch) # Codex
      field command
      patch_rules "$F"
      ;;
    opencode-patch) # the field holding opencode's patch text is unknown: the whole input,
      # each quote followed by " ; " so a header on the first or last line ends there too
      patch_rules "${input//\"/\" ; }"
      ;;
    Bash | PowerShell | '') # none named: the 0.3.1 guard rows send none
      field command
      shell_rules "$F"
      ;;
    *) ;; # AskUserQuestion, question and any other tool pass (arch4 I5)
  esac
}

if [ "$RK_HARNESS" = vibe ] && [ "$event" != pre-tool ]; then
  if [ "$event" = start ]; then
    esc "$notice $OFF"
    printf '{"system_message": "%s", "hook_specific_output": {"additional_context": "%s"}}\n' "$E" "$E"
  else
    esc "$notice"
    printf '{"system_message": "%s"}\n' "$E"
  fi
  exit 0
fi

case "$event" in
  pre-tool) pre_tool ;;
  start)
    esc "$notice $OFF"
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "%s"}}\n' "$E" "$E"
    ;;
  post-compact)
    printf '%s%s\n%s\n' "$pfx" "[surviving-compaction] Context was just compacted and rk does not run, so no handoff file was looked up. Treat statements in the summary about running agents, running commands and uncommitted work as unverified; check them before acting." "$notice"
    ;;
  pre-compact) printf '%s%s\n' "$pfx" "$notice" ;;
  *)
    esc "$notice"
    printf '{"systemMessage": "%s"}\n' "$E"
    ;;
esac
exit 0
