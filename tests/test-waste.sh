#!/usr/bin/env bash
# Tests for tools/waste.sh (bash test-waste.sh). Builds temp git repos under $WASTE_TEST_DIR
# (default: a new dir under $TMPDIR); a passing run removes them, a failing run keeps
# them and prints their folder. Prints FAIL lines, "waste tests ok" when all pass;
# exits 1 on any failure.
set -uo pipefail
unset CDPATH CODEX_THREAD_ID OPENCODE_SESSION_ID VIBE_SESSION RK_VIBE_PID RK_HARNESS
# PKG, SCRIPTS, HOOKS: the code under test; X, native, unixy, jq, links that are links:
# what differs on Windows (test_stand_in.py)
SH="$(python3 -I "$(dirname "$0")/test_stand_in.py" sh)" && eval "$SH" || exit 1
W="$(cd "$PKG/tools" && pwd -P)/waste.sh"
base="${WASTE_TEST_DIR:-${TMPDIR:-/tmp}}"
mkdir -p "$base" && base="$(unixy "$(native "$base")")" || exit 1  # no short name (RUNNER~1)
T="$(cd "$base" && pwd -P)/waste-test-$(date -u +%Y%m%dT%H%M%SZ)-$$"
mkdir -p "$T"
fail=0
LOG="$T/last.log"

bad() { echo "FAIL $*"; [ -s "$LOG" ] && sed 's/^/    | /' "$LOG"; fail=1; }
# run <want: ok|no> <name> <args...>: run waste.sh, check the exit status.
run() {
  local want="$1" name="$2"; shift 2
  if bash "$W" "$@" >"$LOG" 2>&1; then got=ok; else got=no; fi
  [ "$got" = "$want" ] || bad "$name: want $want, got $got"
}
exists() { [ -e "$2" ] || [ -L "$2" ] || bad "$1: missing $2"; }
gone() { if [ -e "$2" ] || [ -L "$2" ]; then bad "$1: still there $2"; fi; }
# mkrepo <dir> [pm]: git repo with the waste dirs ignored (pm/ created when asked).
mkrepo() {
  mkdir -p "$1" && git -C "$1" init -q
  printf 'pm/waste/\nWASTE/\n' > "$1/.gitignore"
  if [ "${2:-}" = pm ]; then mkdir -p "$1/pm"; fi
}
# run_at <stamp> <want: ok|no> <name> <args...>: like run, but the helper's clock is fixed to
# <stamp> (a stub `date` first on PATH, test only; waste.sh is untouched). Cases that
# pre-create a destination need a stamp that cannot move: a window of "the next few
# seconds" breaks under load or when the clock ticks while it is built.
REAL_DATE="$(command -v date)"
mkdir -p "$T/clock"
printf '#!/bin/sh\nif [ "$*" = "-u +%%Y%%m%%dT%%H%%M%%SZ" ] && [ -n "${WASTE_TEST_STAMP:-}" ]; then echo "$WASTE_TEST_STAMP"; else exec "%s" "$@"; fi\n' "$REAL_DATE" > "$T/clock/date"
chmod +x "$T/clock/date"
run_at() {
  local stamp="$1" want="$2" name="$3"; shift 3
  if WASTE_TEST_STAMP="$stamp" PATH="$T/clock:$PATH" bash "$W" "$@" >"$LOG" 2>&1; then got=ok; else got=no; fi
  [ "$got" = "$want" ] || bad "$name: want $want, got $got"
}

# ---- basics -------------------------------------------------------------------
r="$T/basic"; mkrepo "$r" pm; echo v > "$r/f.txt"; mkdir -p "$r/d"; echo x > "$r/d/g"
run ok basic_pm tester "old file" "$r/f.txt" "$r/d"
gone basic_pm "$r/f.txt"; gone basic_pm "$r/d"
ls "$r"/pm/waste/*/f.txt >/dev/null 2>&1 || bad "basic_pm: f.txt not in pm/waste/<stamp>/"
grep -q '^| [0-9TZ]* | tester | f.txt | pm/waste/[0-9TZ]*/f.txt | old file |$' "$r/pm/waste/LEDGER.md" \
  || bad "basic_pm: ledger row"
echo n > "$r/n.txt"; run ok native_path tester t "$(native "$r/n.txt")"  # C:/... on Windows
gone native_path "$r/n.txt"
if [ -n "$X" ]; then  # the other ways to write it: C:\..., c:/..., the root as git prints it
  n="$(native "$r")"; g="$(git -C "$r" rev-parse --show-toplevel)"
  f=n
  for d in "${n//\//\\}\\" "c${n#?}/" "$g/"; do
    f="n$f"; echo n > "$r/$f"; run ok "native_path $d" tester t "$d$f"
    gone "native_path $d" "$r/$f"
  done
else  # the same here: a folder C: that is $T, and a realpath that leaves C:/... as it is
  mkdir -p "$T/drive" "$T/drive-nogit/pm"; ln -s "$T" "$T/drive/C:"; : > "$T/drive-nogit/pm/ledger.jsonl"
  printf '#!/bin/sh\nfor a; do :; done\ncase "$a" in C:*) echo "$a";; *) exec "%s" "$@";; esac\n' \
    "$(command -v realpath)" > "$T/drive/realpath"
  chmod +x "$T/drive/realpath"
  for d in basic drive-nogit; do
    echo n > "$T/$d/c.txt"
    (cd "$T/drive" && PATH="$T/drive:$PATH" bash "$W" tester t "C:/$d/c.txt" >"$LOG" 2>&1) \
      || bad "drive_path: C:/$d/c.txt not wasted"
    gone drive_path "$T/$d/c.txt"
  done
fi

r="$T/legacy"; mkrepo "$r"; echo v > "$r/f.txt"
run ok basic_legacy_WASTE tester t "$r/f.txt"
ls "$r"/WASTE/*/f.txt >/dev/null 2>&1 || bad "basic_legacy_WASTE: not under WASTE/"

r="$T/link"; mkrepo "$r" pm; echo keep > "$r/target"; ln -s target "$r/lnk"
run ok symlink_arg_moved_as_link tester t "$r/lnk"
gone symlink_arg "$r/lnk"; exists symlink_arg "$r/target"
[ -L "$(ls -d "$r"/pm/waste/*/lnk)" ] || bad "symlink_arg: wasted item is not the link"

r="$T/refuse"; mkrepo "$r" pm; echo x > "$r/-rf"; mkdir -p "$T/norepo"; echo x > "$T/norepo/f"
run no repo_root tester t "$r"
run no repo_root_dot tester t "$r/."
run no outside_repo tester t "$T/norepo/f"
run no pm_itself tester t "$r/pm"
run no dot_git tester t "$r/.git"
run no dot_git_child tester t "$r/.git/HEAD"
run no missing tester t "$r/nope"
(cd "$r" && bash "$W" tester t ./-rf >"$LOG" 2>&1) || bad "leading_dash: ./-rf not wasted"
git -C "$r" rev-parse --git-dir >/dev/null 2>&1 || bad "refuse: repo broken"

# ---- F1: case-insensitive bypass (.GIT, nested root, waste dir) -----------------
r="$T/f1"; mkrepo "$r" pm; mkrepo "$r/Inner"; echo x > "$r/Inner/f"
run no F1_dot_GIT tester t "$r/.GIT"
run no F1_dot_Git_child tester t "$r/.Git/HEAD"
git -C "$r" status >/dev/null 2>&1 || bad "F1: repo lost its .git"
run no F1_nested_root_case tester t "$r/INNER"
run no F1_nested_root tester t "$r/Inner"
run no F1_nested_dot_git tester t "$r/Inner/.GIT"
exists F1_nested "$r/Inner/.git"
echo y > "$r/a"; run ok F1_setup tester t "$r/a"
run no F1_waste_dir_case tester t "$r/PM/WASTE"
run no F1_ledger_case tester t "$r/pm/Waste/ledger.md"
exists F1_ledger "$r/pm/waste/LEDGER.md"

# ---- F2: the helper's own package dir (the guard's code, hook/, lives there) --
k="$T/kit"; mkrepo "$k"; P="$k/src/research_kit"   # 0.3.2 W5: the helper ships in tools/
mkdir -p "$P/tools" "$P/scripts/hook"; cp "$W" "$P/tools/waste.sh"
echo guard > "$P/scripts/hook/main.py"; echo x > "$k/other"
ln -s "$P/tools/waste.sh" "$T/waste-link.sh"
for tgt in "$P/scripts/hook/main.py" "$P/SCRIPTS" "$P" "$k/src" "$P/tools/waste.sh"; do
  if bash "$P/tools/waste.sh" a b "$tgt" >"$LOG" 2>&1; then bad "F2_own_package: wasted $tgt"; fi
done
if bash "$T/waste-link.sh" a b "$P/scripts/hook/main.py" >"$LOG" 2>&1; then
  bad "F2_via_symlinked_script: wasted the guard"
fi
exists F2 "$P/scripts/hook/main.py"
bash "$P/tools/waste.sh" a b "$k/other" >"$LOG" 2>&1 || bad "F2: other file in kit repo refused"

# ---- F3: symlinked ledger / waste dirs, control chars ---------------------------
out="$T/outside"; mkdir -p "$out/.ssh"; echo "OWNERKEY" > "$out/.ssh/authorized_keys"
r="$T/f3a"; mkrepo "$r"; mkdir -p "$r/WASTE"; ln -s "$out/.ssh/authorized_keys" "$r/WASTE/LEDGER.md"
echo j > "$r/junk"; echo j > "$r/junk2"
run no F3_ledger_symlink crit3 t "$r/junk"
run no F3_reason_newline crit3 $'x\nssh-ed25519 ATTACKERKEY evil\n#' "$r/junk2"
[ "$(cat "$out/.ssh/authorized_keys")" = OWNERKEY ] || bad "F3: outside file changed"
exists F3_ledger "$r/junk"; exists F3_reason_newline "$r/junk2"
r="$T/f3b"; mkrepo "$r"; mkdir -p "$out/w"; ln -s "$out/w" "$r/WASTE"; echo s > "$r/secret"
run no F3_WASTE_symlink crit3 t "$r/secret"
r="$T/f3c"; mkrepo "$r"; mkdir -p "$out/p"; ln -s "$out/p" "$r/pm"; echo s > "$r/secret"
run no F3_pm_symlink crit3 t "$r/secret"
r="$T/f3d"; mkrepo "$r" pm; mkdir -p "$out/pw"; ln -s "$out/pw" "$r/pm/waste"; echo s > "$r/secret"
run no F3_pm_waste_symlink crit3 t "$r/secret"
r="$T/f3e"; mkrepo "$r" pm; mkdir -p "$out/st" "$r/pm/waste"; echo s > "$r/secret"
ln -s "$out/st" "$r/pm/waste/20260101T000000Z"
run_at 20260101T000000Z no F3_symlink_in_destination crit3 t "$r/secret"
[ -z "$(ls -A "$out/st")" ] || bad "F3_symlink_in_destination: wrote outside"
[ -z "$(find "$out/w" "$out/p" "$out/pw" -mindepth 1)" ] || bad "F3: something landed outside"
for s in "$r/secret"; do exists F3 "$s"; done
run no F3_reason_tab crit3 $'a\tb' "$r/secret"
run no F3_who_pipe 'a|b' t "$r/secret"
run no F3_reason_pipe a 'x | y' "$r/secret"

# ---- F4: agent settings and secrets (glob over several repos) -------------------
for n in p1 p2; do
  mkrepo "$T/projs/$n"; mkdir -p "$T/projs/$n/.claude"
  echo s > "$T/projs/$n/.claude/settings.json"; echo k > "$T/projs/$n/.env"
  echo k > "$T/projs/$n/.env.local"; echo f > "$T/projs/$n/f.txt"
done
mkdir -p "$T/projs/p1/sub"; echo k > "$T/projs/p1/sub/.ENV"; mkdir -p "$T/projs/p1/.CLAUDE2"
run no F4_claude_dir tester t "$T/projs/p1/.claude"
run no F4_claude_case tester t "$T/projs/p1/.Claude/settings.json"
run no F4_env tester t "$T/projs/p1/.env"
run no F4_env_local tester t "$T/projs/p1/.env.local"
run no F4_env_nested_case tester t "$T/projs/p1/sub/.ENV"
run no F4_root_gitignore tester t "$T/projs/p1/.GITIGNORE"
bash "$W" tester t "$T"/projs/*/{.[!.],}* >"$LOG" 2>&1
for n in p1 p2; do
  for f in .git .gitignore .claude/settings.json .env .env.local; do exists "F4_glob_$n" "$T/projs/$n/$f"; done
done
# the delete guard: the launcher (0.3.2, D-421) running this checkout's rk (RK_HOOK_BIN)
G="$HOOKS/rk-hook.sh"; RKH="$T/rk-under-test"
printf '#!/bin/sh\nexec "%s" -I "%s" "$@"\n' "$(command -v python3)" "$SCRIPTS/rk.py" > "$RKH"
chmod +x "$RKH"
for c in "bash $W a b $T/projs/*/*" "bash $W a b ~/*" "$W a b \$HOME/{.[!.],}*"; do
  d="$(jq -n --arg c "$c" '{tool_input:{command:$c}}' | RK_HOOK_BIN="$RKH" bash "$G" pre-tool | jq -r '.hookSpecificOutput.permissionDecision // empty')"
  [ "${d:-none}" = none ] || bad "F4_hook: '$c' -> $d (want none = normal prompt)"
done
for n in p1 p2; do gone "F4_glob_plain_files_$n" "$T/projs/$n/f.txt"; done

# ---- F5: ledger injection through file names ----------------------------------
r="$T/f5"; mkrepo "$r" pm; echo x > "$r/a | b | c |"; echo y > "$r/n"$'\n'"| 2020 | user | fake"
run ok F5_pipe_name tester t "$r/a | b | c |"
grep -qF '| tester | a \| b \| c \| | pm/waste/' "$r/pm/waste/LEDGER.md" || bad "F5_pipe_name: | not escaped"
run no F5_newline_name tester t "$r/n"$'\n'"| 2020 | user | fake"
exists F5_newline_name "$r/n"$'\n'"| 2020 | user | fake"
grep -q '| 2020 |' "$r/pm/waste/LEDGER.md" && bad "F5: forged row in ledger"

# ---- F6: waste dir must be gitignored -----------------------------------------
r="$T/f6"; mkdir -p "$r/pm" "$r/secrets"; git -C "$r" init -q; printf '/secrets/\n' > "$r/.gitignore"
echo key > "$r/secrets/key"
run no F6_waste_not_ignored tester t "$r/secrets"
exists F6 "$r/secrets/key"
r="$T/f6b"; mkrepo "$r"; printf 'WASTE/*\n!WASTE/LEDGER.md\n' > "$r/.gitignore"; echo x > "$r/f"
run ok F6_legacy_ignore_pattern tester t "$r/f"
[ -z "$(git -C "$r" status --porcelain --untracked-files=all | grep -v 'LEDGER.md\|.gitignore')" ] \
  || bad "F6: wasted file shows in git status"

# ---- F8: never overwrite an existing destination --------------------------------
r="$T/f8"; mkrepo "$r" pm; echo new > "$r/f"
mkdir -p "$r/pm/waste/20260101T000000Z"; echo old > "$r/pm/waste/20260101T000000Z/f"
run_at 20260101T000000Z no F8_destination_exists tester t "$r/f"
[ "$(cat "$r/f")" = new ] || bad "F8: source changed"
[ "$(cat "$r/pm/waste/20260101T000000Z/f")" = old ] || bad "F8: old copy overwritten"
grep -q 'destination exists' "$LOG" || bad "F8: refused for another reason than the existing destination"
# the stub only fixes the stamp: another stamp (the real clock) still wastes the file
run ok F8_other_stamp_still_works tester t "$r/f"
gone F8_other_stamp "$r/f"
[ "$(cat "$r/pm/waste/20260101T000000Z/f")" = old ] || bad "F8: old copy changed by a later run"

# ---- crit3 r2: N1-N5, U1 ------------------------------------------------------
mkrepo "$T/evil"; mkdir -p "$T/home/docs"; echo d > "$T/home/docs/a"
printf 'WASTE/\npm/waste/\n' >> "$T/evil/.git/info/exclude"  # ignore check passes too
if GIT_DIR="$T/evil/.git" GIT_WORK_TREE="$T/home" bash "$W" c t "$T/home/docs" >"$LOG" 2>&1; then
  bad "N1_GIT_env_redirect: wasted outside any repo"
fi
exists N1 "$T/home/docs/a"
r="$T/n2"; mkrepo "$r"; echo real > "$r/keep"; echo nl > "$r/keep"$'\n'
run no N2_trailing_newline_name c t "$r/keep"$'\n'
[ "$(cat "$r/keep")" = real ] || bad "N2: sibling 'keep' was moved"
exists N2 "$r/keep"$'\n'
r="$T/n3"; mkrepo "$r" pm
mkdir -p "$r/app1" "$r/app2/.Claude" "$r/vend/lib" "$r/app3/x" "$r/ok1" "$r/ok2" "$r/kit/.claude-plugin"
echo k > "$r/app1/.env"; echo s > "$r/app2/.Claude/settings.json"; git -C "$r/vend/lib" init -q
echo k > "$r/app3/x/.ENV.local"; echo e > "$r/ok1/.env.example"; echo e > "$r/ok2/.envrc"
run no N3_dir_holds_env c t "$r/app1"
run no N3_dir_holds_claude c t "$r/app2"
run no N3_dir_holds_nested_repo c t "$r/vend"
run no N3_dir_holds_env_local_deep c t "$r/app3"
run no N3_dir_holds_claude_plugin c t "$r/kit"
run ok N3_dir_with_env_example c t "$r/ok1"
run ok N3_dir_with_envrc c t "$r/ok2"
for d in app1/.env app2/.Claude/settings.json vend/lib/.git app3/x/.ENV.local kit/.claude-plugin; do
  exists N3 "$r/$d"
done
r="$T/n4"; mkrepo "$r" pm; printf 'waste/\n' > "$r/pm/.gitignore"; mkdir -p "$r/sub"
echo x > "$r/sub/.gitignore"
run no N4_pm_gitignore c t "$r/pm/.gitignore"
run no N4_sub_gitignore c t "$r/sub/.gitignore"
run no N4_root_gitignore_case c t "$r/.GitIgnore"
exists N4 "$r/pm/.gitignore"
r="$T/n5"; mkrepo "$r"; mkdir -p "$r/.claude-plugin"; echo m > "$r/.claude-plugin/marketplace.json"
run no N5_claude_plugin c t "$r/.claude-plugin"
run no N5_claude_plugin_child c t "$r/.Claude-Plugin/marketplace.json"
exists N5 "$r/.claude-plugin/marketplace.json"
r="$T/u1"; mkrepo "$r"
for f in .envrc .environment.yml .env.example .env.sample .env.template env.py .env.local .ENV.production .env; do
  echo x > "$r/$f"
done
for f in .envrc .environment.yml .env.example .env.sample .env.template env.py; do run ok "U1_allowed_$f" c t "$r/$f"; done
for f in .env.local .ENV.production .env; do run no "U1_refused_$f" c t "$r/$f"; exists U1 "$r/$f"; done
r="$T/msg"; mkdir -p "$r"; git -C "$r" init -q; echo x > "$r/f"
run no not_ignored_message c t "$r/f"
grep -q "rk-init" "$LOG" && grep -q "add the line 'WASTE/' to" "$LOG" || bad "not_ignored_message: not actionable"

# ---- no git: the nearest parent folder with pm/ledger.jsonl is the root ---------
r="$T/nogit"; mkdir -p "$r/pm" "$r/a/b" "$r/inner/pm" "$r/.claude" "$r/dead/.git"
: > "$r/pm/ledger.jsonl"; : > "$r/inner/pm/ledger.jsonl"
echo x > "$r/a/b/f"; echo y > "$r/inner/g"; echo k > "$r/.env"; echo z > "$r/dead/h"
run ok nogit_file c t "$r/a/b/f"
gone nogit_file "$r/a/b/f"
ls "$r"/pm/waste/*/a/b/f >/dev/null 2>&1 || bad "nogit_file: not in the root's pm/waste"
run no nogit_nested_root c t "$r/inner"
run ok nogit_nearest_root c t "$r/inner/g"
ls "$r"/inner/pm/waste/*/g >/dev/null 2>&1 || bad "nogit_nearest_root: wrong root"
run no nogit_root c t "$r"
run no nogit_pm c t "$r/pm"
run no nogit_waste c t "$r/pm/waste"
run no nogit_env c t "$r/.env"
run no nogit_claude c t "$r/.claude"
# a .git that git cannot read is a repo git should have answered for: refused
run no nogit_broken_git c t "$r/dead/h"
exists nogit "$r/dead/h"; exists nogit "$r/inner/pm/ledger.jsonl"
run no nogit_no_ledger c t "$T/norepo/f"
grep -q "git repo" "$LOG" && grep -q "pm/ledger.jsonl" "$LOG" || bad "nogit_no_ledger: message"
# no .git marks an inner project further down: its ledger does
mkdir -p "$r/old/deep/pm"; : > "$r/old/deep/pm/ledger.jsonl"
run no nogit_holds_a_project c t "$r/old"
exists nogit_holds_a_project "$r/old/deep/pm/ledger.jsonl"
# weekly files that lost pm/ledger.jsonl are a ledger too
mkdir -p "$T/lost/pm/ledger/2026" "$r/in/deep/pm/ledger/2026"; echo x > "$T/lost/f"
: > "$T/lost/pm/ledger/2026/12-W52-ledger.jsonl"; : > "$r/in/deep/pm/ledger/2026/12-W52-ledger.jsonl"
run ok lost_marker_root c t "$T/lost/f"
run no lost_marker_inner_project c t "$r/in"
exists lost_marker_inner_project "$r/in/deep/pm/ledger/2026/12-W52-ledger.jsonl"
# the root's own ledger, without git and with it
run no nogit_own_ledger c t "$r/pm/ledger.jsonl"
exists nogit_own_ledger "$r/pm/ledger.jsonl"
r="$T/gitledger"; mkrepo "$r" pm; : > "$r/pm/ledger.jsonl"
run no git_own_ledger c t "$r/pm/ledger.jsonl"
exists git_own_ledger "$r/pm/ledger.jsonl"
# the weekly files and their folders are the ledger too; pm/backups/ is not
for kind in git nogit; do
  r="$T/weeks-$kind"; mkdir -p "$r/pm/ledger/2026" "$r/pm/backups"; : > "$r/pm/ledger.jsonl"
  if [ "$kind" = git ]; then mkrepo "$r" pm; fi
  w="pm/ledger/2026/12-W52-ledger.jsonl"; k="pm/ledger/2026/12-W52-ledger (conflicted copy).jsonl"
  : > "$r/$w"; : > "$r/$k"; echo o > "$r/pm/backups/old.jsonl"
  for f in pm/ledger pm/ledger/2026 "$w" "$k"; do
    run no "weeks_$kind $f" c t "$r/$f"
    exists "weeks_$kind" "$r/$f"
  done
  run ok "weeks_${kind}_backups" c t "$r/pm/backups"
done
# a folder find cannot read all of: a hit counts all the same, and no hit proves nothing
if [ -n "$X" ]; then
  echo "left out: unreadable folders (on Windows chmod takes no right to read away)"
elif [ "$(id -u)" = 0 ]; then
  echo "SKIP unreadable folders: root reads everything"
else
  for kind in git nogit; do
    r="$T/unread-$kind"; mkdir -p "$r/pm"; : > "$r/pm/ledger.jsonl"
    if [ "$kind" = git ]; then mkrepo "$r" pm; fi
    for d in env inner none; do mkdir -p "$r/$d"/{a,b,c,d,e,f,g,h}; done
    mkdir -p "$r/env/m" "$r/inner/m/pm"
    echo k > "$r/env/m/.env"; : > "$r/inner/m/pm/ledger.jsonl"
    chmod 000 "$r"/{env,inner,none}/[a-h]
    run no "unread_${kind}_env" c t "$r/env"
    # without git the search for a ledger comes first and already meets [a-h]
    if [ "$kind" = git ]; then want="holds .env"; else want="cannot be read"; fi
    grep -q "$want" "$LOG" || bad "unread_${kind}_env: message"
    run no "unread_${kind}_none" c t "$r/none"
    grep -q "cannot be read" "$LOG" || bad "unread_${kind}_none: message"
    run no "unread_${kind}_inner" c t "$r/inner"
    if [ "$kind" = nogit ]; then
      grep -q "project of its own" "$LOG" || bad "unread_nogit_inner: message"
    fi
    chmod -R u+rwx "$r"
    exists "unread_$kind" "$r/env/m/.env"; exists "unread_$kind" "$r/none/a"
    run ok "unread_${kind}_readable_again" c t "$r/none"
  done
fi
# a home folder with a ledger is no root for what lies in no repo (~/.ssh)
r="$T/homeroot"; mkdir -p "$r/pm" "$r/.ssh"; : > "$r/pm/ledger.jsonl"; echo k > "$r/.ssh/id"
HOME="$r" run no nogit_home c t "$r/.ssh"
exists nogit_home "$r/.ssh/id"

# DB-241: a passing run removes its temp repos (symlinks inside point outside and are
# not followed); a failing run keeps them and says where, for a look
if [ "$fail" = 0 ]; then
  case "$T" in */waste-test-*) rm -rf -- "$T" ;; esac
  echo "waste tests ok"
else
  echo "test repos left in $T"
fi
exit "$fail"
