"""The rule for a teammate's shell line, and which commands only read.

A part of the hooks: __init__.py lists all of them.

`only_reads` says of one command that it only reads, for the waste rule and for this
one. `why` judges a whole line of a teammate: `_TeamLine` goes through it part by part,
and its commands are proven by class: only reading with any option (`_team_a`), reading
with known options (`_team_b`), writing under a temp folder (`_team_c`).
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Callable
from typing import NamedTuple

from research_kit.scripts import constants, hook
from research_kit.scripts.hook import guard

# ---- commands that only read --------------------------------------------------------

# the options of a command that are known: short ones without a value, short ones taking
# the rest of the word or the next word, long ones (a value after = or in the next word)
Options = tuple[str, str, frozenset[str]]
# readers that read only with these options (an allowlist: none runs a program or
# writes a file). Ceiling: rg documents a config file named by RIPGREP_CONFIG_PATH whose
# lines are options (so --pre), and git documents diff.external / GIT_EXTERNAL_DIFF and
# textconv drivers that diff / log / show run: a file the command text does not show
# runs the helper, like a script that calls it (not judged here)
READ_OPTS: dict[str, Options] = {
    # not rg --pre, --pre-glob, --search-zip, --hostname-bin
    "rg": ("0abcFHhiIlLnNopPqsSuUvVwx.", "ABCdeEfgjmMrtT", frozenset({
        "--", "--regexp", "--fixed-strings", "--ignore-case", "--word-regexp",
        "--line-number", "--context", "--after-context", "--before-context",
        "--glob", "--type", "--count", "--files-with-matches",
        "--hidden", "--files", "--no-heading", "--heading", "--sort", "--sortr",
        "--json", "--no-ignore", "--no-ignore-vcs", "--follow", "--max-count",
        "--max-depth", "--smart-case", "--case-sensitive", "--with-filename",
        "--no-filename", "--only-matching", "--invert-match", "--multiline",
        "--iglob", "--type-not", "--files-without-match", "--color", "--column",
        "--no-messages", "--max-columns", "--stats", "--count-matches", "--quiet",
        "--null", "--pretty", "--vimgrep", "--trim", "--no-line-number",
        "--line-regexp", "--text", "--unrestricted", "--no-config", "--type-list",
    })),
    "diff": ("abBdeEinNpqrsTtuwyZ", "CUWxXILSF", frozenset({  # not -l: it runs pr
        "--", "--brief", "--unified", "--context", "--recursive", "--new-file",
        "--ignore-case", "--ignore-all-space", "--ignore-space-change",
        "--ignore-blank-lines", "--strip-trailing-cr", "--exclude", "--color",
        "--report-identical-files", "--normal", "--side-by-side", "--width", "--text",
        "--unidirectional-new-file", "--ignore-tab-expansion",
        "--ignore-trailing-space", "--ignore-matching-lines", "--label",
        "--show-c-function", "--show-function-line", "--exclude-from", "--minimal",
        "--suppress-common-lines", "--left-column", "--no-dereference",
        "--expand-tabs", "--initial-tab", "--tabsize", "--from-file", "--to-file",
        "--help", "--version",
    })),
    "shellcheck": ("ahVx", "CeifoPsSW", frozenset({
        "--", "--external-sources", "--severity", "--shell", "--format", "--exclude",
        "--include", "--enable", "--source-path", "--color", "--check-sourced",
        "--extended-analysis", "--list-optional", "--norc", "--version",
        "--wiki-link-count", "--help",
    })),
}
# find: its tests and options that run nothing and write no file (not -exec*, -ok*,
# -delete, -fprint*, -fls); a word like -7 (-mtime -7) is a value
FIND_READ: frozenset[str] = frozenset({
    "-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-type", "-maxdepth",
    "-mindepth", "-newer", "-mtime", "-mmin", "-size", "-empty", "-print", "-print0",
    "-prune", "-not", "-o", "-a", "-or", "-and", "-L", "-H", "-P",
    "-wholename", "-iwholename", "-regextype", "-xtype", "-depth", "-d", "-printf",
    "-ls", "-atime", "-amin", "-ctime", "-cmin", "-perm", "-user", "-group", "-uid",
    "-gid", "-nouser", "-nogroup", "-links", "-lname", "-ilname", "-inum", "-samefile",
    "-readable", "-writable", "-executable", "-true", "-false", "-quit", "-follow",
    "-xdev", "-mount", "-E", "-x", "-s",
})


def only_reads(w: list[str]) -> bool:
    """The words `w` of a simple command (quotes removed, none that the shell still
    expands) only read: a class A command, git diff / log / show without --output or a
    prefix git takes for it (D-265), sed -n with a print-only script, bash -n / sh -n
    with no other option, find with FIND_READ words, rg / diff / shellcheck with
    READ_OPTS options, sort / uniq / file as TEAM_B says."""
    n: str = w[0]
    a: list[str] = w[1:]
    if _team_a(w, []):
        return True
    if n in TEAM_B:
        return TEAM_B[n](a)
    if n == "git":
        return _git_shows(a)
    if n == "sed":
        return len(a) > 1 and a[0] == "-n" and bool(
            re.fullmatch(r"[0-9][0-9,$p;]*", a[1])
        ) and all(x[:1] != "-" for x in a[2:])
    if n in ("bash", "sh"):
        return a[:1] == ["-n"] and all(x[:1] not in ("-", "+") for x in a[1:])
    if n == "find":
        return all(
            x[:1] != "-" or x in FIND_READ or bool(re.fullmatch(r"-\d+[A-Za-z]?", x))
            for x in a
        )
    return n in READ_OPTS and _known([x for x in a if x[:1] == "-"], READ_OPTS[n])


def _known(words: list[str], options: Options) -> bool:
    """Every option word in `words` consists of `options`."""
    flags, vals, longs = options
    for x in words:
        if x[:2] == "--":
            if x.split("=", 1)[0] not in longs:
                return False
            continue
        for c in x[1:]:  # a cluster: a value option takes the rest of the word
            if c in vals:
                break
            if c not in flags:
                return False
    return True


def _git_shows(a: list[str]) -> bool:
    """git diff / log / show that writes no file."""
    i, _ = _git_start(a)
    return a[i:i + 1] in (["diff"], ["log"], ["show"]) and not any(
        guard.shell.is_long(x, ("--output",)) for x in a[i + 1:]
    )


def _git_start(a: list[str]) -> tuple[int, list[str]]:
    """(where the words of git go on after -C <dir> and --no-pager, those folders)."""
    i: int = 0
    dirs: list[str] = []
    while a[i:i + 1] in (["-C"], ["--no-pager"]):
        if a[i] == "-C":
            dirs += a[i + 1:i + 2]
            i += 1
        i += 1
    return i, dirs


# ---- what the shell expands ---------------------------------------------------------

# quoted or escaped $ * ? [ { ~ are hidden from the expansion check (U+E2xx)
LIT: dict[int, int] = {ord(c): 0xE200 + ord(c) for c in "$*?[{~"}
UNLIT: dict[int, int] = {v: k for k, v in LIT.items()}
# a $ that expands to a plain value, or that both shells read as a plain character
PLAIN_VAR: re.Pattern[str] = re.compile(
    r"\$(?:[A-Za-z_][A-Za-z0-9_]*(?![\[:A-Za-z0-9_])|\{[A-Za-z_][A-Za-z0-9_]*\}"
    r"|[0-9?$!@*-](?![\[{:])|#(?![A-Za-z0-9_{\[:])"
    r"|(?=[ \t\n\"/.,;|&)%]|\Z))"
)
# outside "...": '..', an escaped character and $'..' are read as they stand, to the
# end of the line when the quote stays open
AS_IT_STANDS: re.Pattern[str] = re.compile(
    r"'[^']*'?|\\.?|\$'(?:\\.|[^'\\])*'?", re.S
)


def _mask(skel: str) -> str:
    """The lexed line with every quoted or escaped $ * ? [ { ~ hidden (LIT), $ in
    "..." kept: a word that still holds one after shlex is expanded by bash."""
    out: list[str] = []
    q: str = ""
    i: int = 0
    while i < len(skel):
        c: str = skel[i]
        if c == "\\" and q != "'" and i + 1 < len(skel):
            out.append(c + skel[i + 1].translate(LIT))
            i += 2
            continue
        plain: bool = not q or (q == '"' and c == "$")
        out.append(c if plain else c.translate(LIT))
        if q:
            q = "" if c == q else q
        elif c in "'\"":
            q = c
        i += 1
    return "".join(out)


def _wild(word: str) -> bool:
    """A masked word bash or zsh would still expand: $, a glob, a brace list, a
    leading ~ or = (zsh: =cmd is a path from PATH)."""
    return (
        any(c in word for c in "$*?[" + hook.constants.SUB) or word[:1] == "~"
        or bool(re.match(r"=[\w./-]", word))
        or ("{" in word and ("," in word or ".." in word))
    )


def plain_vars(cmd: str) -> bool:
    """Every $ bash or zsh (the Bash tool may run zsh) expands in `cmd` is
    $name, ${name}, $<digit> or a special parameter ($? $# $$ $! $@ $* $-), or a $
    both read as a plain character. Not proven: $[ ], $( ), ${...} with a flag,
    operator, subscript or @P, zsh's $name[..] / $name:mod / $~ $= $^ $+, which
    evaluate a value as arithmetic, a name, a pattern or a prompt. An unquoted # that
    starts a word starts a comment to the line's end, as in Lexer: else a #' there
    would open a quote that hides the next line's ${a[v]}."""
    quoted: bool = False  # inside "..."
    word: bool = True  # a word starts here
    i: int = 0
    while i < len(cmd):
        c: str = cmd[i]
        plain: re.Match[str] | None = None
        if c in "'\\$" and not quoted:
            plain = AS_IT_STANDS.match(cmd, i)
        if c == "$" and plain is None:
            plain = PLAIN_VAR.match(cmd, i)
            if plain is None:
                return False
        if plain is not None:
            i = plain.end()
        elif c == "#" and word:
            end: int = cmd.find("\n", i)
            i = len(cmd) if end < 0 else end
        else:
            quoted = quoted != (c == '"')
            i += 2 if c == "\\" else 1
        word = not quoted and c in " \t\n" + hook.constants.SEPS
    return True


# ---- where a path leads -------------------------------------------------------------

# entries a cp -R check walks; more: not proven. A pm folder with a year of logs has
# 20,000, looked through in half a second; the hook has 30 s, and a slow disk needs room
WALK_CAP: int = 60_000


def _temp(word: str, repo: str) -> bool:
    """D-294: masked `word` is an absolute path with no expansion and no "..", under
    a temp folder (/tmp, /private/tmp, /var/folders, $TMPDIR, %TEMP%) after resolving
    links, and not inside the repo."""
    p: str = word.translate(UNLIT)
    if _wild(word) or ".." in p or not guard.shell.is_absolute(p):
        return False
    return not in_repo(p, repo) and in_temp(p)


def in_temp(path: str) -> bool:
    """`path` resolves to a temp folder or below it (/tmp, /private/tmp,
    /var/folders, $TMPDIR, %TEMP%, %TMP%)."""
    real: str = os.path.realpath(hook.base.drive(path)) + os.sep
    return any(
        real.startswith(os.path.realpath(r).rstrip(os.sep) + os.sep)
        for r in ("/tmp", "/private/tmp", "/var/folders", os.environ.get("TMPDIR"),
                  os.environ.get("TEMP"), os.environ.get("TMP"))
        if r and os.path.realpath(r) != os.path.realpath(os.sep)
    )


def in_repo(path: str, repo: str) -> bool:
    """`path` resolves to the repo folder or below it."""
    root: str = os.path.realpath(repo).rstrip(os.sep) + os.sep
    return (os.path.realpath(hook.base.drive(path)) + os.sep).startswith(root)


def _links(paths: list[str]) -> str:
    """The symlink among the paths and the entries below them, or that there are over
    WALK_CAP entries (not proven), named for refusal; '' without one."""
    seen: int = 0
    for p in paths:
        if os.path.islink(p):
            return f"{p} is a link"
        for top, dirs, files in os.walk(p) if os.path.isdir(p) else []:
            for x in dirs + files:
                seen += 1
                if seen > WALK_CAP:
                    return f"{p} has over {WALK_CAP} entries to look through for links"
                if os.path.islink(os.path.join(top, x)):
                    return f"{os.path.join(top, x)} is a link"
    return ""


# ---- the teammate command rule (D-286, D-291 to D-294) ------------------------------
# A subagent's Bash line in a repo with a ledger, where the delete, ledger and waste
# rules have no opinion: a line that only reads (classes A, B) or writes only under a
# temp folder (class C), and one test run, rk command or temp-folder script (D-292),
# alone or piped into read-only filters (TEAM_FILTERS, D-546), get no decision: the
# normal permission check (D-309, the hooks never allow); every other line is denied
# with the part that broke the rule and the way out (refusal: rk run, the lead).
# "sandbox": "off" in the main checkout's pm/config.json ends this rule and no other
# (D-692, _sandbox_off).
# The PowerShell tool stays outside (D-293). The proof holds for bash and zsh (the
# Bash tool may run either). Ceilings: a command found through a relative PATH entry
# (., bin) after cd; config the line does not show in the session repo (git textconv,
# diff.external, fsmonitor: git runs only there, _team_git), RIPGREP_CONFIG_PATH;
# shell options the user set (zsh GLOB_SUBST makes a plain $v a pattern); a link or
# hard link into the repo made outside this rule (cp copies no link, ln is not here).

# the refusal's fixed tail; refusal puts the failing part before it (D-546)
TEAM_DENY: str = (  # D-573: rk run for any line, with or without a task worktree
    "Any line, reads included, also runs sandboxed (macOS, Linux): "
    "rk run -- sh -c '<line>' outside a task worktree writes only to temp folders, "
    "rk run -C <your task worktree> -- sh -c '<line>' in that worktree too. "
    "Network: a temp-folder script as one plain line (the lead reads it first), never "
    "rk run. What needs other writes or is refused goes as a plain line with "
    "absolute paths in a file: send the path, go on with what does not wait."
)
LEAD_COMMITS: str = (  # D-301
    "a teammate does not commit: list the files in your report, the lead commits them"
)
TEAM_MAX: int = 4000


# ---- class A: only reading, with any option -----------------------------------------

# any options, expansions and globs; none of their options runs a program or writes a
# file but those of EVALUATES, which may evaluate a word (a subscript, a sum): judged
# apart
EVALUATES: frozenset[str] = frozenset({"printf", "test", "[", "[[", "read"})
# test's options that evaluate their word as arithmetic or as a variable's name
TEST_EVAL: frozenset[str] = frozenset({
    "-v", "-R", "-t", "-eq", "-ne", "-lt", "-le", "-gt", "-ge",
})
# the operators of [[ that evaluate nothing: before one word, between two
TEST_ONE: re.Pattern[str] = re.compile(r"-[abcdefghknoprsuwxzGLNOS]")
TEST_TWO: frozenset[str] = frozenset({"=", "==", "!=", "=~", "-nt", "-ot", "-ef"})
ANY_WORDS: frozenset[str] = frozenset({
    "cat", "head", "tail", "wc", "ls", "stat", "du", "df", "pwd", "cd", "echo", "true",
    "false", "basename", "dirname", "realpath", "readlink", "which", "type",
    "date", "id", "whoami", "uname", "printenv", "nl", "cut", "tr",
    "comm", "column", "fold", "rev", "tac", "paste", "join", "expand", "od", "hexdump",
    "strings", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "cksum", "cmp", "jq",
    "grep", "egrep", "fgrep",
})
# names a for / read may set: not PATH, IFS, ..., nor zsh's lower-case
# specials (path, fpath, cdpath, argv, options, status, prompt, ...: the shortest has 4
# letters); the nouns are none in zsh 5.9 with all its modules loaded (DB-212)
SAFE_NAME: re.Pattern[str] = re.compile(
    r"[a-z][a-z0-9_]{0,2}|line|file|item|name|word|test|repo|host|user|dest|task|note"
    r"|stage|entry|value|branch|commit|target"
)
# an option word of read: flags, then maybe one that takes a value, the rest of the word
READ_OPTION: re.Pattern[str] = re.compile(r"-[rse]*(?:([adnNptui])(.*))?", re.S)


def _team_a(w: list[str], m: list[str]) -> bool:
    """Class A (`w` the words, `m` masked): it only reads. EVALUATES only with no
    expansion: printf without -v, a test that evaluates (TEST_EVAL) with plain numbers,
    read with lower-case names."""
    n: str = w[0]
    a: list[str] = w[1:]
    if n == "command":
        return a[:1] == ["-v"]
    if n == "sleep":  # DB-276: one plain number (5, 0.5); no unit, option or list
        return len(a) == 1 and re.fullmatch(r"\d+(\.\d+)?", a[0]) is not None
    if n not in EVALUATES:
        return n in ANY_WORDS
    if any(_wild(x) for x in m[1:]):
        return False
    if n == "printf":
        return not any(x.startswith("-v") for x in a)
    if n == "read":
        return _read_names(a)
    return _test_reads(n, a)


def _test_reads(n: str, a: list[str]) -> bool:
    """The test `n` (test, [ or [[) with the words `a` evaluates none of them.
    [[ x -eq 1 ]] and zsh's [ x -eq 1 ] run a $( ) in the value of x, and so do -x and
    -eq where a number belongs (minus x): a test with a TEST_EVAL word is one
    comparison of plain numbers, or -t with one. A [[ is one test with an operator of
    TEST_ONE or TEST_TWO, or one word."""
    if n == "[[" and a[-1:] != ["]]"]:
        return False
    if a[-1:] in (["]"], ["]]"]):
        a = a[:-1]
    if a[:1] == ["!"]:
        a = a[1:]
    if TEST_EVAL.intersection(a):
        op: str = "".join(a[-2:-1])
        plain: bool = all(re.fullmatch(r"\d+", x) for x in [*a[:-2], a[-1]])
        return plain and op not in ("-v", "-R") and len(a) == 3 - (op == "-t")
    return n != "[[" or len(a) == 1 or (
        len(a) == 2 and TEST_ONE.fullmatch(a[0]) is not None
    ) or (len(a) == 3 and a[1] in TEST_TWO)


def _read_names(args: list[str]) -> bool:
    """read's variable names (also -a's) are SAFE_NAME names, and so
    is each value of an option bash reads with one, unless _read_value knows it."""
    names: list[str] = []
    i: int = 0
    while i < len(args):
        x: str = args[i]
        i += 1
        if x == "--":
            names += args[i:]
            break
        if x[:1] != "-" or x == "-":
            names.append(x)
            continue
        option: re.Match[str] | None = READ_OPTION.fullmatch(x)
        if option is None:
            return False
        letter, val = option.groups("")
        if letter and not val:
            val = "".join(args[i:i + 1])
            i += 1
        if letter and not _read_value(letter, val):
            names.append(val)
    return all(SAFE_NAME.fullmatch(n) for n in names)


def _read_value(letter: str, val: str) -> bool:
    """The value of read's option is no name for zsh either, which reads -n and -p with
    none and -t with an optional number, so a word there is a name (read -t
    PATH). A -p value is bash's prompt and zsh's first name, name?prompt: proven when
    the part before ? is empty, a SAFE_NAME, or holds no [ and a character zsh refuses
    in a name (read -p "name: " x; DB-212)."""
    if letter == "p":
        head: str = val.split("?", 1)[0]
        if not head or SAFE_NAME.fullmatch(head):
            return True
        if "[" not in head and re.search(r"\W", head, re.A):
            return True
    return letter != "a" and re.fullmatch(r"[0-9.]+", val) is not None


# ---- class B: reading, with known options -------------------------------------------

GIT_READ: frozenset[str] = frozenset({
    "status", "log", "diff", "show", "blame", "grep", "ls-files", "ls-tree", "cat-file",
    "rev-parse", "rev-list", "merge-base", "describe", "shortlog", "for-each-ref",
    "show-ref", "name-rev", "check-ignore", "diff-tree", "count-objects",
})
GIT_NEVER: tuple[str, ...] = ("--output", "--open-files-in-pager", "--ext-diff")
# subcommands that read when this word, or none ([]), comes first
GIT_FIRST: dict[str, tuple[list[str], ...]] = {
    "reflog": ([], ["show"]),
    "stash": (["list"], ["show"]),
    "worktree": (["list"],),
}
# subcommands with a listing form: its options without a value, those with one
GIT_LISTS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "branch": (
        frozenset({"-a", "-r", "-v", "-vv", "--list", "--show-current"}),
        frozenset({"--contains", "--merged", "--no-merged"}),
    ),
    "tag": (frozenset({"-l", "--list"}), frozenset()),
}
SORT_WRITES: tuple[str, ...] = (
    "--output", "--compress-program", "--temporary-directory"
)
# -o, or -T (its temp files go to any folder), in a cluster; -k, -t and -S take the rest
SORT_CLUSTER: re.Pattern[str] = re.compile(r"-(?!-)[^ktSoT]*[oT]")


def _team_b(w: list[str], repo: str, cwd: str) -> bool:
    """Class B, on words with no expansion: readers judged by an option allowlist."""
    n: str = w[0]
    a: list[str] = w[1:]
    if n == "git":
        return _team_git(a, repo, cwd)
    if n == "rk":  # 5c: list / show / recent / note list wait for a no-write test
        return a in (["--help"], ["-h"], ["--version"])
    return only_reads(w)


def _sort_reads(a: list[str]) -> bool:
    """sort without an option that names a file, a folder or a program to use."""
    options: list[str] = a[:a.index("--")] if "--" in a else a
    return not any(
        guard.shell.is_long(x, SORT_WRITES) or SORT_CLUSTER.match(x) for x in options
    )


def _uniq_reads(a: list[str]) -> bool:
    """uniq with one operand at most: it writes to the second."""
    ops: int = 0
    skip: bool = False
    for x in a:
        if skip:
            skip = False
        elif x in ("-f", "-s", "-w", "--skip-fields", "--skip-chars", "--check-chars"):
            skip = True
        elif x[:1] != "-" or x == "-":
            ops += 1
    return ops <= 1 and "--" not in a


def _file_reads(a: list[str]) -> bool:
    """file without -C (writes a .mgc) and -z / -Z (may run a decompressor)."""
    return not any(
        guard.shell.is_long(x, ("--compile", "--uncompress", "--uncompress-noreport"))
        or re.match(r"-(?!-).*[CzZ]", x, re.S)
        for x in a
    )


TEAM_B: dict[str, Callable[[list[str]], bool]] = {
    "sort": _sort_reads,
    "uniq": _uniq_reads,
    "file": _file_reads,
}


def _team_git(a: list[str], repo: str, cwd: str) -> bool:
    """Class B git: only -C <dir> / --no-pager before a read-only subcommand form;
    never in a repo a teammate could have written (git runs that repo's config): the
    session's cwd and every -C dir resolve inside the session repo or outside every temp
    folder (the caller refuses git in a line with cd)."""
    i, folders = _git_start(a)
    dirs: list[str] = [cwd]
    for d in folders:
        dirs.append(os.path.join(dirs[-1], hook.base.drive(d)))
    if i >= len(a) or not all(in_repo(d, repo) or not in_temp(d) for d in dirs):
        return False
    return _git_form(a[i], a[i + 1:])


def _git_form(sub: str, more: list[str]) -> bool:
    """git `sub` with the words `more` only reads."""
    if any(x.startswith("-O") or guard.shell.is_long(x, GIT_NEVER) for x in more):
        return False
    if sub in GIT_FIRST:
        return more[:1] in GIT_FIRST[sub]
    if sub in GIT_LISTS:
        return _git_listing(more, *GIT_LISTS[sub])
    if sub == "remote":
        return more in ([], ["-v"]) or (
            len(more) == 2 and more[0] == "get-url" and more[1][:1] != "-"
        )
    if sub == "config":
        return more in (["--list"], ["-l"]) or (
            more[:1] in (["--get"], ["--get-all"]) and len(more) in (2, 3)
            and all(x[:1] != "-" for x in more[1:])
        )
    return sub in GIT_READ


def _git_listing(
    more: list[str], flags: frozenset[str], vals: frozenset[str]
) -> bool:
    """git branch / tag in a listing form: only `flags`, `vals` with their value, and
    operands (patterns) only next to --list / -l / -n."""
    ops: bool = False
    i: int = 0
    while i < len(more):
        x: str = more[i]
        i += 1
        if x.split("=", 1)[0] in vals:
            i += 1 if "=" not in x and more[i:i + 1] and more[i][:1] != "-" else 0
        elif x[:1] == "-" and x not in flags and not re.fullmatch(r"-n[0-9]*", x):
            return False
        elif x[:1] != "-":
            ops = True
    return not ops or any(
        x in ("--list", "-l") or re.fullmatch(r"-n[0-9]*", x) for x in more
    )


# ---- class C: writing under a temp folder -------------------------------------------

# cp copies no link as a link (no -P, -a, --no-dereference); -R walks its sources
WRITE_OPTS: dict[str, Options] = {
    "tee": ("aip", "", frozenset({
        "--append", "--ignore-interrupts", "--output-error",
    })),
    "cp": ("RrpfinvLHxu", "", frozenset({
        "--recursive", "--force", "--interactive", "--no-clobber", "--verbose",
        "--preserve", "--update", "--dereference",
    })),
    "mv": ("finv", "", frozenset({
        "--force", "--interactive", "--no-clobber", "--verbose",
    })),
}


def _team_c(w: list[str], m: list[str], repo: str, cwd: str, cd: bool) -> str:
    """Class C, on words with no expansion: tee, mkdir, touch write only temp
    paths; cp writes only under its temp destination, mv moves only temp paths
    (D-294). `cd`: the line changes the folder. '' when it holds, else why not."""
    n: str = w[0]
    opts, ops = _operands(w[1:], m[1:])
    if n in ("mkdir", "touch"):
        known: bool = bool(ops) and set(opts) <= {"-p", "-v"}
    else:
        known = _known(opts, WRITE_OPTS[n]) and (n == "tee" or len(ops) > 1)
    if not known:
        return "an option or a form of it that is not on the list"
    copies: bool = n in ("cp", "mv")
    targets: list[str] = _targets(n, ops[:-1], ops[-1]) if copies else []
    # a cp may read from anywhere; an mv takes its sources away
    written: list[str] = [*(ops[-1:] if n == "cp" else ops), *targets]
    if not all(_temp(x, repo) for x in written):
        return "a write outside the temp folder"
    return _copies_link(opts, ops[:-1], targets, cwd, cd) if n == "cp" else ""


def _operands(words: list[str], masked: list[str]) -> tuple[list[str], list[str]]:
    """(the option words, the others, masked)."""
    opts: list[str] = []
    ops: list[str] = []
    end: bool = False
    for x, mx in zip(words, masked):
        if end or x[:1] != "-" or x == "-":
            ops.append(hook.base.drive(mx))
        elif x == "--":
            end = True
        else:
            opts.append(x)
    return opts, ops


def _targets(n: str, srcs: list[str], dest: str) -> list[str]:
    """The name that cp or mv (`n`) gives each source: a link already there is followed.
    In a folder that is dest/<its last part>; a source ending in / copies its contents
    into the destination itself (cp -R)."""
    real: str = os.path.realpath(dest.translate(UNLIT))
    into: bool = len(srcs) > 1 or dest.endswith("/") or os.path.isdir(real)
    out: list[str] = []
    for s in srcs:
        last: str = s.rstrip("/").rsplit("/", 1)[-1]
        inner: bool = into and last not in ("", ".")
        out.append(f"{dest.rstrip('/')}/{last}" if inner else dest)
    if n == "cp" and any(s.endswith("/") for s in srcs):
        out.append(dest)
    return out


def _copies_link(
    opts: list[str], srcs: list[str], targets: list[str], cwd: str, cd: bool
) -> str:
    """Why cp may copy or follow a link, '' when it does not (-R: no link in a source,
    none in an existing destination tree; the last of -H / -L counts, and a line with
    `cd` has no relative -R source: where it stands is not known)."""
    longs: dict[str, str] = {"--recursive": "R", "--dereference": "L"}
    letters: str = "".join(
        longs.get(x, "") if x[:2] == "--" else x[1:] for x in opts
    )
    if "R" not in letters and "r" not in letters:
        return ""
    paths: list[str] = [s.translate(UNLIT) for s in srcs]
    if cd and not all(guard.shell.is_absolute(p) for p in paths):
        return "after `cd` a source of cp -R needs its full path"
    follow: bool = letters.rfind("L") > letters.rfind("H")
    if not follow and (part := _links([os.path.join(cwd, p) for p in paths])):
        return f"{part}; cp -RL copies the files that links lead to"
    part = _links([os.path.realpath(t.translate(UNLIT)) for t in targets])
    return f"in the target {part}; copy into a new folder" if part else ""


def _team_xargs(w: list[str], m: list[str]) -> bool:
    """xargs with known flags and a class A command (not class B: the
    items xargs appends may be options, and only class A has no harmful one)."""
    i, sure = guard.shell.past_options("xargs", w, 1)
    if not sure:
        return False
    return i >= len(w) or (
        w[i] not in EVALUATES | {"command"} and _team_a(w[i:], m[i:])
    )


# ---- a test run, an rk command, a script (D-292) ------------------------------------

# the scripts that may run from any folder, by the program that runs them; from a temp
# folder any script may
SCRIPTS: dict[str, str] = {"bash": "test-*.sh", "sh": "test-*.sh", "node": ""}


def split_who(words: list[str]) -> tuple[list[str], list[str]]:
    """(the names after --who, the other words) of an `rk browser` line; '' for a --who
    without a name. browser.py reads its line with this too, so that the guard and the
    command never see two different callers."""
    names: list[str] = []
    rest: list[str] = []
    i: int = 0
    while i < len(words):
        if words[i] == "--who":
            names += words[i + 1:i + 2] or [""]
            i += 1
        elif words[i].startswith("--who="):
            names.append(words[i][6:])
        else:
            rest.append(words[i])
        i += 1
    return names, rest


def _team_pass(m: list[str], repo: str) -> bool:
    """D-292 forms (one simple command, masked words): bash|sh <path>/test-*.sh,
    python3 [-I] [-B] <path>/test_*.py, pytest, python3 -m pytest|unittest, npm test,
    any rk command (_rk_pass), python3 / bash / sh / node on a script under a temp
    folder."""
    k: int = 0
    while k < len(m) and constants.ASSIGN.match(m[k]):
        k += 1
    if k == len(m) or _wild(m[k]):
        return False
    n: str = guard.shell.command_name(m[k].translate(UNLIT), False)
    a: list[str] = m[k + 1:]
    if n == "rk":
        return _rk_pass(a, k > 0)
    if n == "npm":
        return a[:1] == ["test"]
    if hook.constants.PY.fullmatch(n):
        while a and re.fullmatch(r"-[IB]+", a[0]):
            a = a[1:]
        return a[:2] in (["-m", "pytest"], ["-m", "unittest"]) or _script(
            a, "test_*.py", repo
        )
    return n == "pytest" or (n in SCRIPTS and _script(a, SCRIPTS[n], repo))


def _rk_pass(a: list[str], assigned: bool) -> bool:
    """Any rk command but rk commit (D-301). rk run only without VAR= words
    (`assigned`: the unsandboxed rk would read them, PYTHONPATH, LD_PRELOAD), and every
    word before its -- (-C: DB-277, --who: DB-287) one the shell does not expand. rk
    browser only with one --who that is not the lead's, no word expanded: without it
    the command takes the caller for the lead (D-711)."""
    if a[:1] == ["run"]:
        end: int = a.index("--") if "--" in a else len(a)
        return not assigned and not any(_wild(x) for x in a[1:end])
    if a and (a[0] == "browser" or _wild(a[0])):
        who: list[str] = split_who(a)[0]
        return not any(_wild(x) for x in a) and len(who) == 1 and (
            who[0] not in ("", "lead")
        )
    return a[:1] != ["commit"]


def _script(a: list[str], tests: str, repo: str) -> bool:
    """The first of the words `a` is a script under a temp folder, or one whose name
    fits `tests`."""
    if not a:
        return False
    name: str = a[0].translate(UNLIT).rsplit("/", 1)[-1]
    return _temp(a[0], repo) or bool(
        tests and not _wild(a[0]) and fnmatch.fnmatchcase(name, tests)
    )


# ---- the parts a refusal names ------------------------------------------------------


def refusal(part: str) -> str:
    """The teammate refusal: where the line left the rule (D-546), then the way out."""
    return (
        f"Hand it to the lead: this line leaves the teammates' read-only list at "
        f"{part}. {TEAM_DENY}"
    )


def _team_mark(cmd: str, marks: tuple[str, ...]) -> str:
    """The first of `marks` in the raw `cmd`, named for the refusal ('' if none)."""
    hits: list[tuple[int, str]] = [(cmd.find(t), t) for t in marks if t in cmd]
    if not hits:
        return ""
    mark: str = min(hits)[1]
    return {"`": "a backtick", "<<": "`<<` (a heredoc)"}.get(mark, f"`{mark}`")


def quoted(words: list[str]) -> str:
    """Words as one quoted part of a refusal, one line, at most 60 characters."""
    text: str = " ".join(" ".join(words).split())
    return f"`{text if len(text) <= 60 else text[:57] + '...'}`"


def _expanded(masked: list[str]) -> str:
    """The first word that the shell would expand, named for the refusal ('' if
    none)."""
    for x in masked:
        if _wild(x):
            return f"`{x.translate(UNLIT)}` (expanded by the shell)"
    return ""


# ---- the line -----------------------------------------------------------------------

# D-546: what may follow a D-292 form in its pipeline; each judged as class A, sort and
# uniq by _team_b: no output file, no temp folder of their own
TEAM_FILTERS: frozenset[str] = frozenset({
    "grep", "egrep", "fgrep", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "nl",
})
TEAM_FLOW: frozenset[str] = frozenset(
    {"!", "if", "then", "elif", "else", "fi", "while", "do", "done"}
)


def why(cmd: str, repo: str, cwd: str) -> str:
    """The verdict on a teammate's Bash line in `repo`, run in `cwd`. '' = no hook
    decision (D-309): a proven line, or one test run, rk command or temp-folder script
    (D-292) alone or piped into read-only filters (D-546); else it is denied: the part
    of the line where it left the rule, for refusal."""
    try:
        lx: guard.lexer.Lexer = guard.lexer.Lexer(cmd, False, [0])
        top, subs = lx.run()
        toks: list[tuple[bool, str]] = guard.shell.tokens(_mask(top))
    except guard.lexer.Unreadable:
        return "a part the guard cannot read"
    if subs:
        return _team_mark(cmd, ("$(", "`", "<(", ">("))
    line: _TeamLine = _TeamLine(cmd, toks, lx.docs, repo, cwd)
    after: str | None = line.after_pass()
    if after == "":
        return ""
    fail: str = line.fail()
    # a test run or rk command first: name what follows it
    return fail and (after or fail)


class _Row(NamedTuple):
    """A simple command of the line, without the flow words before it (if, do, ...)."""

    pipe: int  # the number of its pipeline
    cmd: guard.shell.Cmd
    m: list[str]  # its words, masked
    w: list[str]  # its words


class _TeamLine:
    """A teammate's line. Its methods give back the first part that breaks the rule,
    named for refusal, '' when none does."""

    def __init__(
        self, cmd: str, toks: list[tuple[bool, str]], docs: list[str], repo: str,
        cwd: str,
    ) -> None:
        """`toks`: the words of `cmd`, lexed and masked; `docs`: its heredoc bodies."""
        self.cmd: str = cmd
        self.repo: str = repo
        self.cwd: str = cwd
        self.docs: list[str] = docs
        self.pipes: list[list[guard.shell.Cmd]] = guard.shell.pipelines(toks, docs)
        # each operator with the word after it, "" when none follows
        self.ops: list[tuple[str, str]] = [
            (t, "" if last else nxt)
            for (op, t), (last, nxt) in zip(toks, [*toks[1:], (True, "")]) if op
        ]
        self.rows: list[_Row] = []
        self.loop: bool = False  # a command may run more than once
        self.bare: bool = False  # a redirection without a command writes a file
        for p, pipe in enumerate(self.pipes):
            for c in pipe:
                self._add(p, c)
        self.names: list[str] = [r.w[0] for r in self.rows]
        self.loop = self.loop or "for" in self.names
        # the pipelines with a cp or mv
        self.copies: list[int] = [r.pipe for r in self.rows if r.w[0] in ("cp", "mv")]

    def _add(self, pipe: int, c: guard.shell.Cmd) -> None:
        """Adds a command as a row, unless it is flow words alone; notes a loop."""
        m: list[str] = c.words
        while m and m[0] in TEAM_FLOW:
            self.loop = self.loop or m[0] in ("while", "do")
            m = m[1:]
        # `done > f` and `fi > f` hold what the commands before them print
        closed: bool = c.words[-1:] in (["done"], ["fi"])
        self.bare = self.bare or (c.writes and not m and not closed)
        if m:
            self.rows.append(_Row(pipe, c, m, [x.translate(UNLIT) for x in m]))

    # a D-292 form and what follows it

    def after_pass(self) -> str | None:
        """None when the line does not start with a D-292 form (_team_pass); '' when it
        is that command alone (as before, a VAR= prefix included) or, with no VAR=
        prefix, with redirections that keep the rule and piped (| or |&) into
        TEAM_FILTERS only (D-546)."""
        if not self.pipes or not _team_pass(self.pipes[0][0].words, self.repo):
            return None
        if not self.ops and not self.docs and len(self.pipes[0]) == 1:
            return ""
        words: list[str] = self.pipes[0][0].words
        name: str = next(x for x in words if not constants.ASSIGN.match(x))
        after: str = f"after `{guard.shell.command_name(name.translate(UNLIT), False)}`"
        only: str = (
            f"(only a pipe into {', '.join(sorted(TEAM_FILTERS))} may follow, and `>` "
            "to /dev/null or a temp folder)"
        )
        if self.docs:
            return f"`<<` (a heredoc) {after} {only}"
        for t, nxt in self.ops:
            # _operator_ok takes ; && || too: what follows them is not looked at here
            if t not in ("|", "|&") and not (
                t in ("<", ">", ">>", ">&") and self._operator_ok(t, nxt)
            ):
                return f"`{t}` {after} {only}"
        if constants.ASSIGN.match(words[0]):
            shown: str = words[0].translate(UNLIT)
            return f"`{shown}` (a VAR= word before a pipe or a redirection)"
        for c in self.pipes[0][1:]:
            if part := self._filter(c, after, only):
                return part
        return ""

    def _filter(self, c: guard.shell.Cmd, after: str, only: str) -> str:
        """A command that a D-292 form is piped into; `after` and `only` say in the
        refusal what it follows and what may."""
        if c.bodies or not c.words:
            return f"`<<<` (a here-string) {after}"
        if part := _expanded(c.words):
            return part
        w: list[str] = [x.translate(UNLIT) for x in c.words]
        if w[0] not in TEAM_FILTERS:
            return f"{quoted(w)} {after} {only}"
        if w[0] in ("sort", "uniq"):
            reads: bool = _team_b(w, self.repo, self.cwd)
        else:
            reads = _team_a(w, c.words)
        if reads:
            return ""
        return f"{quoted(w)} (an option that writes or runs a program)"

    # a line of proven commands

    def fail(self) -> str:
        """'' when the line only reads or writes only under a temp folder, read as
        bash or zsh."""
        if part := self._text() or self._operators():
            return part
        for row in self.rows:
            if row.w[0] == "for":
                part = self._loop_name(row)
            else:
                part = self._form(row) or self._rule(row) or self._race(row)
            if part:
                return part
        if self.copies and self.bare:  # as in _race, wherever it stands
            return "`>` without a command (a write in a line with cp or mv)"
        return "" if len(self.copies) <= 1 else "a second cp or mv"

    def _text(self) -> str:
        """The raw text: its length; $( backtick <( >( anywhere, quotes too, and
        heredocs (<<, <<<); only plain $name / ${name} / special parameters
        (plain_vars)."""
        if len(self.cmd) > TEAM_MAX:
            return f"its length (over {TEAM_MAX} characters)"
        if mark := _team_mark(self.cmd, ("$(", "`", "<(", ">(", "<<")):
            return mark
        if not plain_vars(self.cmd):
            return "an expansion other than a plain $name"
        return ""

    def _operators(self) -> str:
        """The operators: a pipe, a list, a file read, a write to a temp folder."""
        for t, nxt in self.ops:
            if self._operator_ok(t, nxt):
                continue
            shown: str = f"`{t} {nxt.translate(UNLIT)}`"
            if ">" in t:
                return f"{shown} (a redirect outside the temp folder)"
            return shown if "<" in t else f"`{t}`"
        return ""

    def _operator_ok(self, t: str, nxt: str) -> bool:
        """The operator `t` before the word `nxt` keeps the rule."""
        if t == "<":  # no network read
            return not _wild(nxt) and not nxt.startswith(("/dev/tcp/", "/dev/udp/"))
        if t == ">&":
            return nxt in ("1", "2")
        if t in (">", ">>"):
            return nxt == "/dev/null" or _temp(nxt, self.repo)
        return t in ("|", "&&", "||", ";")

    def _loop_name(self, row: _Row) -> str:
        """for <name> [in ...]: the name it sets."""
        if SAFE_NAME.fullmatch("".join(row.w[1:2])) and row.w[2:3] in ([], ["in"]):
            return ""
        return f"{quoted(row.w[:2])} (a loop name it may not set)"

    def _form(self, row: _Row) -> str:
        """How the command is written: its name plain, no VAR= word, no body."""
        n: str = row.w[0]
        if row.m[0] not in ("[", "[[") and _wild(row.m[0]):
            return f"`{n}` (a command name the shell expands)"
        if constants.ASSIGN.match(row.m[0]):
            return f"{quoted([n])} (a VAR= word)"
        if "/" in n:
            return f"{quoted([n])} (a command named by its path)"
        if row.cmd.bodies:
            return f"`{n}` with a heredoc or here-string"
        if n == "git" and "cd" in self.names:  # in which repo is unknown
            return "`git` after `cd` (use git -C <dir>)"
        return ""

    def _rule(self, row: _Row) -> str:
        """What the command does: class A, B or C, or xargs with one of class A."""
        w: list[str] = row.w
        if _team_a(w, row.m):
            return ""
        if part := _expanded(row.m[1:]):  # _form has judged the first
            return part
        if w[0] in ("mkdir", "touch", *WRITE_OPTS):
            reason: str = _team_c(w, row.m, self.repo, self.cwd, "cd" in self.names)
            return f"{quoted(w)} ({reason})" if reason else ""
        if w[0] == "xargs":
            return "" if _team_xargs(w, row.m) else quoted(w)
        if _team_b(w, self.repo, self.cwd):
            return ""
        hint: str = ""
        if _team_pass(row.m, self.repo):
            hint = " (a test run or rk command passes only as the line's first command)"
        elif w[:2] == ["rk", "browser"]:
            hint = " (rk browser needs --who <your own name>)"
        elif w[:2] in (["rk", "commit"], ["git", "commit"]):
            hint = f" ({LEAD_COMMITS})"
        return quoted(w) + hint

    def _race(self, row: _Row) -> str:
        """One cp / mv a line; any other write runs in a pipeline before it and
        outside a loop (a pipeline's commands run at the same time)."""
        n: str = row.w[0]
        writes: bool = row.cmd.writes or n in ("tee", "mkdir", "touch")
        if writes and self.copies and (self.loop or row.pipe >= self.copies[0]):
            return f"`{n}` (a write in a line with cp or mv)"
        return ""
