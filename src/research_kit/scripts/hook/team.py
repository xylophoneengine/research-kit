"""The rule for a teammate's shell line, and which commands only read.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import fnmatch
import os
import re

from research_kit.scripts.hook import base
from research_kit.scripts.hook import shell as hook_shell

# the waste.sh read rule (P9, DB-159): commands that only read, with any options
READERS: frozenset[str] = frozenset(
    {"grep", "egrep", "fgrep", "wc", "head", "tail", "cat", "ls", "cd"}
)
# readers that read only with these options (an allowlist: none runs a program or
# writes a file): short ones without a value, short ones taking the rest of the word
# or the next word, long ones (a value after = or in the next word). Ceiling: rg
# documents a config file named by RIPGREP_CONFIG_PATH whose lines are options (so
# --pre), and git documents diff.external / GIT_EXTERNAL_DIFF and textconv drivers
# that diff / log / show run: a file the command text does not show runs the helper,
# like a script that calls it (not judged here)
READ_OPTS: dict[str, tuple[str, str, frozenset[str]]] = {
    # long options: only common ones (DB-165, DB-200); the short flags cover the rest
    "rg": ("0abcFHhiIlLnNopPqsSuUvVwx.", "ABCdeEfgjmMrtT", frozenset({
        "--", "--regexp", "--fixed-strings", "--ignore-case", "--word-regexp",
        "--line-number", "--context", "--after-context", "--before-context",
        "--glob", "--type", "--count", "--files-with-matches",
    })),
    "diff": ("abBdeEinNpqrsTtuwyZ", "CUWxXILSF", frozenset({  # not -l: it runs pr
        "--", "--brief", "--unified", "--context", "--recursive", "--new-file",
        "--ignore-case", "--ignore-all-space", "--ignore-space-change",
        "--ignore-blank-lines", "--strip-trailing-cr", "--exclude", "--color",
    })),
    "shellcheck": ("ahVx", "CeifoPsSW", frozenset({
        "--", "--external-sources", "--severity", "--shell", "--format", "--exclude",
        "--include", "--enable", "--source-path", "--color", "--check-sourced",
    })),
}
# find: its tests and options that run nothing and write no file (not -exec*, -ok*,
# -delete, -fprint*, -fls); a word like -7 (-mtime -7) is a value; common ones (DB-200)
FIND_READ: frozenset[str] = frozenset({
    "-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-type", "-maxdepth",
    "-mindepth", "-newer", "-mtime", "-mmin", "-size", "-empty", "-print", "-print0",
    "-prune", "-not", "-o", "-a", "-or", "-and", "-L", "-H", "-P",
})
# the teammate rule (M) reads with these too (DB-196): the cut above is the waste
# rule's; none of them runs a program or writes a file (not rg --pre, --pre-glob,
# --search-zip, --hostname-bin)
TEAM_LONGS: dict[str, frozenset[str]] = {
    "rg": frozenset({
        "--hidden", "--files", "--no-heading", "--heading", "--sort", "--sortr",
        "--json", "--no-ignore", "--no-ignore-vcs", "--follow", "--max-count",
        "--max-depth", "--smart-case", "--case-sensitive", "--with-filename",
        "--no-filename", "--only-matching", "--invert-match", "--multiline",
        "--iglob", "--type-not", "--files-without-match", "--color", "--column",
        "--no-messages", "--max-columns", "--stats", "--count-matches", "--quiet",
        "--null", "--pretty", "--vimgrep", "--trim", "--no-line-number",
        "--line-regexp", "--text", "--unrestricted", "--no-config", "--type-list",
    }),
    "diff": frozenset({
        "--report-identical-files", "--normal", "--side-by-side", "--width", "--text",
        "--unidirectional-new-file", "--ignore-tab-expansion",
        "--ignore-trailing-space", "--ignore-matching-lines", "--label",
        "--show-c-function", "--show-function-line", "--exclude-from", "--minimal",
        "--suppress-common-lines", "--left-column", "--no-dereference",
        "--expand-tabs", "--initial-tab", "--tabsize", "--from-file", "--to-file",
        "--help", "--version",
    }),
    "shellcheck": frozenset({
        "--extended-analysis", "--list-optional", "--norc", "--version",
        "--wiki-link-count", "--help",
    }),
}
TEAM_FIND: frozenset[str] = frozenset({
    "-wholename", "-iwholename", "-regextype", "-xtype", "-depth", "-d", "-printf",
    "-ls", "-atime", "-amin", "-ctime", "-cmin", "-perm", "-user", "-group", "-uid",
    "-gid", "-nouser", "-nogroup", "-links", "-lname", "-ilname", "-inum", "-samefile",
    "-readable", "-writable", "-executable", "-true", "-false", "-quit", "-follow",
    "-xdev", "-mount", "-E", "-x", "-s",
})


def _reads(w: list[str], team: bool = False) -> bool:
    """The words `w` of a simple command (quotes removed) only read: a READERS
    command, git diff / log / show without --output or a prefix git takes for it
    (D-265), sed -n with a print-only script, bash -n / sh -n with no other option,
    find with FIND_READ words, rg / diff / shellcheck with READ_OPTS options only;
    for the teammate rule (`team`) also TEAM_FIND and TEAM_LONGS (DB-196)."""
    n: str = w[0]
    i: int = 1
    if n in READERS:
        return True
    if n == "git":
        while w[i:i + 1] in (["-C"], ["--no-pager"]):
            i += 2 if w[i] == "-C" else 1
        return w[i:i + 1] in (["diff"], ["log"], ["show"]) and not any(
            len(a.split("=")[0]) > 2 and "--output".startswith(a.split("=")[0])
            for a in w[i + 1:]
        )
    if n == "sed":
        return len(w) > 2 and w[1] == "-n" and bool(
            re.fullmatch(r"[0-9][0-9,$p;]*", w[2])
        ) and all(a[:1] != "-" for a in w[3:])
    if n in ("bash", "sh"):
        return w[1:2] == ["-n"] and all(a[:1] not in ("-", "+") for a in w[2:])
    if n == "find":
        known: frozenset[str] = FIND_READ | TEAM_FIND if team else FIND_READ
        return all(
            a[:1] != "-" or a in known or bool(re.fullmatch(r"-\d+[A-Za-z]?", a))
            for a in w[1:]
        )
    if n not in READ_OPTS:
        return False
    flags, vals, longs = READ_OPTS[n]
    longs = longs | TEAM_LONGS[n] if team else longs
    for a in w[1:]:
        if a[:2] == "--" and a.split("=", 1)[0] not in longs:
            return False
        if a[:1] == "-" and a[:2] != "--":
            for c in a[1:]:  # a cluster: a value option takes the rest of the word
                if c in vals:
                    break
                if c not in flags:
                    return False
    return True


# ---- teammate command rule (M: D-286, D-291 to D-294, arch1-r6 I8) ------------
# A subagent's Bash line in a repo with a ledger, where the delete, ledger and waste
# rules have no opinion: a line that only reads (classes A, B) or writes only under a
# temp folder (class C), and one test run, rk command or temp-folder script (D-292),
# alone or piped into read-only filters (TEAM_FILTERS, D-546), get no decision: the
# normal permission check (D-309, the hooks never allow); every other line is denied
# with the part that broke the rule and the way out (_team_text: rk run, the lead).
# "sandbox": "off" in the main checkout's pm/config.json ends this rule and no other
# (D-692, _sandbox_off).
# The PowerShell tool stays outside (D-293). The proof holds for bash and zsh (the
# Bash tool may run either). Ceilings: a command found through a relative PATH entry
# (., bin) after cd; config the line does not show in the session repo (git textconv,
# diff.external, fsmonitor: git runs only there, round 2 F2 / B1), RIPGREP_CONFIG_PATH;
# shell options the user set (zsh GLOB_SUBST makes a plain $v a pattern); a link or
# hard link into the repo made outside this rule (cp copies no link, ln is not here).
# the refusal's fixed tail; _team_text puts the failing part before it (D-546)
TEAM_DENY: str = (  # D-573: rk run for any line, with or without a task worktree
    "Any line, reads included, also runs sandboxed (macOS, Linux): "
    "rk run -- sh -c '<line>' outside a task worktree writes only to temp folders, "
    "rk run -C <your task worktree> -- sh -c '<line>' in that worktree too. "
    "Network: a temp-folder script as one plain line (the lead reads it first), never "
    "rk run. What needs other writes or is refused goes as a plain line with "
    "absolute paths in a file: send the path, go on with what does not wait."
)
TEAM_MAX: int = 4000
# D-546: what may follow a D-292 form in its pipeline; each judged as in I8 (class A,
# sort and uniq by _team_b: no output file, no temp folder of their own)
TEAM_FILTERS: frozenset[str] = frozenset({
    "grep", "egrep", "fgrep", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "nl",
})
# class A: any options, expansions and globs; none of their options runs a program or
# writes a file (printf -v, test / [ -v -R and read evaluate a subscript: judged apart)
TEAM_A: frozenset[str] = frozenset({
    "cat", "head", "tail", "wc", "ls", "stat", "du", "df", "pwd", "cd", "echo",
    "printf", "true", "false", "test", "[", "read", "basename", "dirname", "realpath",
    "readlink",
    "which", "type", "date", "id", "whoami", "uname", "printenv", "nl", "cut", "tr",
    "comm", "column", "fold", "rev", "tac", "paste", "join", "expand", "od", "hexdump",
    "strings", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "cksum", "cmp", "jq",
    "grep", "egrep", "fgrep",
})
TEAM_FLOW: frozenset[str] = frozenset(
    {"!", "if", "then", "elif", "else", "fi", "while", "do", "done"}
)
GIT_READ: frozenset[str] = frozenset({
    "status", "log", "diff", "show", "blame", "grep", "ls-files", "ls-tree", "cat-file",
    "rev-parse", "rev-list", "merge-base", "describe", "shortlog", "for-each-ref",
    "show-ref", "name-rev", "check-ignore", "diff-tree", "count-objects",
})
GIT_NEVER: tuple[str, ...] = ("--output", "--open-files-in-pager", "--ext-diff")
# cp copies no link as a link (no -P, -a, --no-dereference: F3); -R walks its sources
CP_OPTS: tuple[str, frozenset[str]] = ("RrpfinvLHxu", frozenset({
    "--recursive", "--force", "--interactive", "--no-clobber", "--verbose",
    "--preserve", "--update", "--dereference",
}))
WALK_CAP: int = 2000  # entries a cp -R check walks; more: not proven
MV_OPTS: tuple[str, frozenset[str]] = ("finv", frozenset({
    "--force", "--interactive", "--no-clobber", "--verbose",
}))
# quoted or escaped $ * ? [ { ~ are hidden from the expansion check (U+E2xx)
LIT: dict[int, int] = {ord(c): 0xE200 + ord(c) for c in "$*?[{~"}
UNLIT: dict[int, int] = {v: k for k, v in LIT.items()}
# names a for / read may set (blind10 B1): not PATH, IFS, ..., nor zsh's lower-case
# specials (path, fpath, cdpath, argv, options, status, prompt, ...: the shortest has 4
# letters); the nouns are none in zsh 5.9 with all its modules loaded (DB-212)
SAFE_NAME: re.Pattern[str] = re.compile(
    r"[a-z][a-z0-9_]{0,2}|line|file|item|name|word|test|repo|host|user|dest|task|note"
    r"|stage|entry|value|branch|commit|target"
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
        if q == "'":
            q = "" if c == "'" else q
            out.append(c.translate(LIT))
        elif q == '"':
            q = "" if c == '"' else q
            out.append(c if c == "$" else c.translate(LIT))
        else:
            q = c if c in "'\"" else ""
            out.append(c)
        i += 1
    return "".join(out)


def _wild(word: str) -> bool:
    """A masked word bash or zsh would still expand: $, a glob, a brace list, a
    leading ~ or = (zsh: =cmd is a path from PATH)."""
    return (
        any(c in word for c in "$*?[" + hook_shell.SUB) or word[:1] == "~"
        or bool(re.match(r"=[\w./-]", word))
        or ("{" in word and ("," in word or ".." in word))
    )


def _temp(word: str, repo: str) -> bool:
    """D-294: masked `word` is an absolute path with no expansion and no "..", under
    a temp folder (/tmp, /private/tmp, /var/folders, $TMPDIR, %TEMP%) after resolving
    links, and not inside the repo."""
    p: str = word.translate(UNLIT)
    if _wild(word) or ".." in p or not hook_shell._absolute(p):
        return False
    return not _inside(p, repo) and _in_temp(p)


def _in_temp(path: str) -> bool:
    """`path` resolves to a temp folder or below it (/tmp, /private/tmp,
    /var/folders, $TMPDIR, %TEMP%, %TMP%)."""
    real: str = os.path.realpath(base._drive(path)) + os.sep
    return any(
        real.startswith(os.path.realpath(r).rstrip(os.sep) + os.sep)
        for r in ("/tmp", "/private/tmp", "/var/folders", os.environ.get("TMPDIR"),
                  os.environ.get("TEMP"), os.environ.get("TMP"))
        if r and os.path.realpath(r) != os.path.realpath(os.sep)
    )


PLAIN_VAR: re.Pattern[str] = re.compile(
    r"\$(?:[A-Za-z_][A-Za-z0-9_]*(?![\[:A-Za-z0-9_])|\{[A-Za-z_][A-Za-z0-9_]*\}"
    r"|[0-9?$!@*-](?![\[{:])|#(?![A-Za-z0-9_{\[:]))"
)


def _plain_vars(cmd: str) -> bool:
    """F1, B2: every $ bash or zsh (the Bash tool may run zsh) expands in `cmd` is
    $name, ${name}, $<digit> or a special parameter ($? $# $$ $! $@ $* $-), or a $
    both read as a plain character. Not proven: $[ ], $( ), ${...} with a flag,
    operator, subscript or @P, zsh's $name[..] / $name:mod / $~ $= $^ $+, which
    evaluate a value as arithmetic, a name, a pattern or a prompt. An unquoted # that
    starts a word starts a comment to the line's end, as in _Lexer (crit2 R2-B1: a
    #' there opened a quote that hid the next line's ${a[v]})."""
    q: str = ""
    i: int = 0
    n: int = len(cmd)
    word: bool = True  # a word starts here
    while i < n:
        c: str = cmd[i]
        if q == "'":
            q = "" if c == "'" else q
        elif c == "\\":
            i += 1
        elif c == '"':
            q = "" if q else '"'
        elif c == "'" and not q:
            q = "'"
        elif c == "#" and not q and word:
            j: int = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        elif c == "$" and cmd[i + 1:i + 2] == "'" and not q:  # $'..': literal
            i += 2
            while i < n and cmd[i] != "'":
                i += 2 if cmd[i] == "\\" else 1
        elif c == "$":
            var: re.Match[str] | None = PLAIN_VAR.match(cmd, i)
            if var is not None:
                i = var.end() - 1
            elif cmd[i + 1:i + 2] not in ("", " ", "\t", "\n", '"', "/", ".", ",", ";",
                                          "|", "&", ")", "%"):
                return False
        word = not q and c in " \t\n" + hook_shell.SEPS
        i += 1
    return True


def _links(paths: list[str]) -> bool:
    """Some path, or an entry below it, is a symlink, or there are over WALK_CAP
    entries (not proven)."""
    seen: int = 0
    for p in paths:
        if os.path.islink(p):
            return True
        for top, dirs, files in os.walk(p) if os.path.isdir(p) else []:
            for x in dirs + files:
                seen += 1
                if seen > WALK_CAP or os.path.islink(os.path.join(top, x)):
                    return True
    return False


def _read_names(args: list[str]) -> bool:
    """read's variable names (also -a's) are SAFE_NAME names (5a, blind10 B1), and so
    is each value of an option bash reads with one, unless it is a number: zsh reads
    -n and -p with none and -t with an optional number, so a word there is a name
    (blind10 B2: read -t PATH). A -p value is bash's prompt and zsh's first name,
    name?prompt: proven when the part before ? is empty, a SAFE_NAME, or holds no [
    and a character zsh refuses in a name (read -p "name: " x; DB-212)."""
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
        for j, ch in enumerate(x[1:], 1):
            if ch in "adnNptui":  # takes a value: the rest of the word, else the next
                val: str = x[j + 1:] or (args[i] if i < len(args) else "")
                i += 0 if x[j + 1:] else 1
                head: str = val.split("?", 1)[0]  # zsh: name?prompt
                prompt: bool = ch == "p" and (
                    not head or bool(SAFE_NAME.fullmatch(head))
                    or ("[" not in head and bool(re.search(r"\W", head, re.A)))
                )
                number: bool = ch != "a" and bool(re.fullmatch(r"[0-9.]+", val))
                names += [] if number or prompt else [val]
                break
            if ch not in "rse":
                return False
    return all(SAFE_NAME.fullmatch(n) for n in names)


def _git_listing(more: list[str], flags: set[str], vals: set[str]) -> bool:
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


def _inside(path: str, repo: str) -> bool:
    """`path` resolves to the repo folder or below it."""
    root: str = os.path.realpath(repo).rstrip(os.sep) + os.sep
    return (os.path.realpath(base._drive(path)) + os.sep).startswith(root)


def _team_git(a: list[str], repo: str, cwd: str) -> bool:
    """I8 class B git: only -C <dir> / --no-pager before a read-only subcommand form;
    never in a repo a teammate could have written (F2, B1: git runs that repo's
    config): the session's cwd and every -C dir resolve inside the session repo or
    outside every temp folder (the caller refuses git in a line with cd)."""
    i: int = 0
    dirs: list[str] = [cwd]
    while a[i:i + 1] in (["-C"], ["--no-pager"]):
        if a[i] == "-C" and a[i + 1:]:
            dirs.append(os.path.join(dirs[-1], base._drive(a[i + 1])))
        i += 2 if a[i] == "-C" else 1
    if i >= len(a) or not all(_inside(d, repo) or not _in_temp(d) for d in dirs):
        return False
    sub: str = a[i]
    more: list[str] = a[i + 1:]
    if any(x.startswith("-O") or hook_shell._long(x, GIT_NEVER) for x in more):
        return False
    if sub in GIT_READ:
        return True
    if sub == "reflog":
        return more[:1] in ([], ["show"])
    if sub == "stash":
        return more[:1] in (["list"], ["show"])
    if sub == "worktree":
        return more[:1] == ["list"]
    if sub == "remote":
        return more in ([], ["-v"]) or (
            len(more) == 2 and more[0] == "get-url" and more[1][:1] != "-"
        )
    if sub == "config":
        return more in (["--list"], ["-l"]) or (
            more[:1] in (["--get"], ["--get-all"]) and len(more) in (2, 3)
            and all(x[:1] != "-" for x in more[1:])
        )
    if sub == "branch":
        return _git_listing(
            more, {"-a", "-r", "-v", "-vv", "--list", "--show-current"},
            {"--contains", "--merged", "--no-merged"},
        )
    if sub == "tag":
        return _git_listing(more, {"-l", "--list"}, set())
    return False


def _team_b(w: list[str], repo: str, cwd: str) -> bool:
    """I8 class B on words with no expansion: readers judged by an option allowlist."""
    n: str = w[0]
    a: list[str] = w[1:]
    if n in ("rg", "find", "diff", "shellcheck", "sed"):
        return _reads(w, True)
    if n in ("bash", "sh"):
        return a[:1] == ["-n"] and _reads(w, True)
    if n == "git":
        return _team_git(a, repo, cwd)
    if n == "rk":  # 5c: list / show / recent / note list wait for a no-write test
        return a in (["--help"], ["-h"], ["--version"])
    if n == "sort":
        for x in a:
            if x == "--":
                break
            if x[:2] == "--" and hook_shell._long(
                x, ("--output", "--compress-program", "--temporary-directory")
            ):
                return False
            if x[:1] == "-" and x[:2] != "--":
                for ch in x[1:]:
                    if ch in "oT":  # -T: its temp files go to any folder
                        return False
                    if ch in "ktS":  # takes a value
                        break
        return True
    if n == "uniq":
        ops: int = 0
        skip: bool = False
        for x in a:
            if skip:
                skip = False
            elif x in ("-f", "-s", "-w", "--skip-fields", "--skip-chars",
                       "--check-chars"):
                skip = True
            elif x[:1] != "-" or x == "-":
                ops += 1
        return ops <= 1 and "--" not in a
    if n == "file":  # not -C (writes a .mgc), not -z / -Z (may run a decompressor)
        return not any(
            hook_shell._long(x, ("--compile", "--uncompress", "--uncompress-noreport"))
            or (x[:1] == "-" and x[:2] != "--" and any(ch in "CzZ" for ch in x))
            for x in a
        )
    return False


def _team_a(w: list[str], m: list[str]) -> bool:
    """I8 class A (`w` the words, `m` masked); printf / test / [ / read only with no
    expansion, without -v (-R), and read with lower-case names (5a)."""
    n: str = w[0]
    a: list[str] = w[1:]
    if n == "command":
        return a[:1] == ["-v"]
    if n == "sleep":  # DB-276: one plain number (5, 0.5); no unit, option or list
        return len(a) == 1 and re.fullmatch(r"\d+(\.\d+)?", a[0]) is not None
    if n not in TEAM_A:
        return False
    if n in ("printf", "test", "[", "read") and any(_wild(x) for x in m[1:]):
        return False
    if n == "printf":
        return not any(x.startswith("-v") for x in a)
    if n in ("test", "["):
        return not any(x in ("-v", "-R") for x in a)
    return n != "read" or _read_names(a)


def _team_c(w: list[str], m: list[str], repo: str, cwd: str, cd: bool) -> bool:
    """I8 class C on words with no expansion: tee, mkdir, touch write only temp
    paths; cp writes only under its temp destination, mv moves only temp paths
    (D-294). F3: the name each source gets there is checked (a link already there is
    followed), cp copies no link (-R: no link in a source, none in an existing
    destination tree; a source ending in / copies its contents into the destination
    itself, crit2 R2-B2; the last of -H / -L counts, and a line with `cd` has no
    relative -R source, R2-m1)."""
    n: str = w[0]
    opts: list[str] = []
    ops: list[str] = []
    end: bool = False
    for x, mx in zip(w[1:], m[1:]):
        if end or x[:1] != "-" or x == "-":
            ops.append(base._drive(mx))
        elif x == "--":
            end = True
        else:
            opts.append(x)
    if n == "tee":
        return all(
            x.split("=", 1)[0] in ("--append", "--ignore-interrupts", "--output-error")
            if x[:2] == "--" else all(ch in "aip" for ch in x[1:])
            for x in opts
        ) and all(_temp(x, repo) for x in ops)
    if n in ("mkdir", "touch"):
        return bool(ops) and all(x in ("-p", "-v") for x in opts) and all(
            _temp(x, repo) for x in ops
        )
    short, longs = CP_OPTS if n == "cp" else MV_OPTS
    if len(ops) < 2 or not all(
        x.split("=", 1)[0] in longs if x[:2] == "--"
        else all(ch in short for ch in x[1:])
        for x in opts
    ):
        return False
    dest: str = ops[-1]
    real: str = os.path.realpath(dest.translate(UNLIT))
    into: bool = len(ops) > 2 or dest.endswith("/") or os.path.isdir(real)
    # the name each source gets: dest/<its last part> (src/ under -R: its contents)
    targets: list[str] = [
        dest.rstrip("/") + "/" + s.rstrip("/").rsplit("/", 1)[-1]
        if into and s.rstrip("/").rsplit("/", 1)[-1] not in ("", ".") else dest
        for s in ops[:-1]
    ]
    targets += [dest] if n == "cp" and any(s.endswith("/") for s in ops[:-1]) else []
    if not all(_temp(x, repo) for x in [dest, *targets]):
        return False
    if n == "mv":
        return all(_temp(s, repo) for s in ops[:-1])
    if not any(x in ("-R", "-r", "--recursive") or (
            x[:2] != "--" and any(ch in "Rr" for ch in x)) for x in opts):
        return True
    if cd and not all(hook_shell._absolute(s.translate(UNLIT)) for s in ops[:-1]):
        return False
    srcs: list[str] = [os.path.join(cwd, s.translate(UNLIT)) for s in ops[:-1]]
    hl: list[str] = [
        ch for x in opts
        for ch in ("L" if x == "--dereference" else "" if x[:2] == "--" else x[1:])
        if ch in "HL"
    ]
    follow: bool = hl[-1:] == ["L"]
    return not (not follow and _links(srcs)) and not _links(
        [os.path.realpath(t.translate(UNLIT)) for t in targets]
    )


def _team_deny(cmd: str, repo: str, cwd: str) -> bool:
    """M's verdict on a teammate's Bash line in `repo`, run in `cwd`: True = deny
    (_team_why names the part); False = no hook decision (D-309)."""
    return bool(_team_why(cmd, repo, cwd))


def _team_text(part: str) -> str:
    """The teammate refusal: where the line left the rule (D-546), then the way out."""
    return (
        f"Hand it to the lead: this line leaves the teammates' read-only list at "
        f"{part}. {TEAM_DENY}"
    )


def _team_why(cmd: str, repo: str, cwd: str) -> str:
    """'' = no hook decision (D-309): a proven line (I8), or one test run, rk command
    or temp-folder script (D-292) alone or piped into read-only filters (D-546);
    else the part of the line where it left the rule, for _team_text."""
    try:
        lx: hook_shell._Lexer = hook_shell._Lexer(cmd, False, [0])
        top, subs = lx.run()
        toks: list[tuple[bool, str]] = hook_shell._words(_mask(top))
    except hook_shell._Unreadable:
        return "a part the guard cannot read"
    if subs:
        return _team_mark(cmd, ("$(", "`", "<(", ">("))
    pipes: list[list[hook_shell._Cmd]] = hook_shell._pipelines(toks, lx.docs)
    piped: str | None = _team_piped(toks, pipes, lx.docs, repo, cwd)
    if piped == "":
        return ""
    fail: str = _team_fail(cmd, repo, cwd, toks, pipes)
    if not fail:
        return ""
    return piped or fail  # a test run or rk command first: name what follows it


def _team_mark(cmd: str, marks: tuple[str, ...]) -> str:
    """The first of `marks` in the raw `cmd`, named for the refusal ('' if none)."""
    hits: list[tuple[int, str]] = [(cmd.find(t), t) for t in marks if t in cmd]
    if not hits:
        return ""
    mark: str = min(hits)[1]
    return {"`": "a backtick", "<<": "`<<` (a heredoc)"}.get(mark, f"`{mark}`")


def _team_cut(words: list[str]) -> str:
    """Words as one quoted part of a refusal, one line, at most 60 characters."""
    text: str = " ".join(" ".join(words).split())
    return f"`{text if len(text) <= 60 else text[:57] + '...'}`"


def _team_piped(toks: list[tuple[bool, str]], pipes: list[list[hook_shell._Cmd]],
                docs: list[str], repo: str, cwd: str) -> str | None:
    """None when the line does not start with a D-292 form (_team_pass); '' when it
    is that command alone (as before, a VAR= prefix included) or, with no VAR=
    prefix, piped (| or |&, 2>&1 allowed) into TEAM_FILTERS only (D-546); else the
    first part after it that breaks this."""
    if not pipes or not _team_pass(pipes[0][0].words, repo):
        return None
    head: hook_shell._Cmd = pipes[0][0]
    name: str = next(x for x in head.words if not hook_shell.ASSIGN.match(x)).translate(
        UNLIT
    )
    after: str = f"after `{hook_shell._name(name, False)}`"
    only: str = "(only a pipe into " + ", ".join(sorted(TEAM_FILTERS)) + " may follow)"
    if not any(o for o, _ in toks) and not docs and len(pipes[0]) == 1:
        return ""
    if docs:
        return f"`<<` (a heredoc) {after} {only}"
    for k, (op, t) in enumerate(toks):
        nxt: str = toks[k + 1][1] if k + 1 < len(toks) and not toks[k + 1][0] else ""
        if op and not (t in ("|", "|&") or (t == ">&" and nxt in ("1", "2"))):
            return f"`{t}` {after} {only}"
    if hook_shell.ASSIGN.match(head.words[0]):
        return f"`{head.words[0].translate(UNLIT)}` (a VAR= word before a pipe)"
    for c in pipes[0][1:]:
        m: list[str] = c.words
        w: list[str] = [x.translate(UNLIT) for x in m]
        if c.bodies or not m:
            return f"`<<<` (a here-string) {after}"
        wild: list[str] = [x for x in m if _wild(x)]
        if wild:
            return f"`{wild[0].translate(UNLIT)}` (expanded by the shell)"
        if w[0] not in TEAM_FILTERS:
            return f"{_team_cut(w)} {after} {only}"
        if not (_team_b(w, repo, cwd) if w[0] in ("sort", "uniq") else _team_a(w, m)):
            return f"{_team_cut(w)} (an option that writes or runs a program)"
    return ""


def _team_fail(cmd: str, repo: str, cwd: str, toks: list[tuple[bool, str]],
               pipes: list[list[hook_shell._Cmd]]) -> str:
    """I8: '' when the line (lexed `toks`, its `pipes` of simple commands, masked)
    only reads or writes only under a temp folder, read as bash or zsh; else the
    first part that breaks it."""
    # 5a: $( backtick <( >( anywhere in the raw text, quotes too; heredocs (<<, <<<);
    # F1 / B2: only plain $name / ${name} / special parameters
    if len(cmd) > TEAM_MAX:
        return f"its length (over {TEAM_MAX} characters)"
    mark: str = _team_mark(cmd, ("$(", "`", "<(", ">(", "<<"))
    if mark:
        return mark
    if not _plain_vars(cmd):
        return "an expansion other than a plain $name"
    for k, (op, t) in enumerate(toks):
        nxt: str = toks[k + 1][1] if k + 1 < len(toks) and not toks[k + 1][0] else ""
        if op and not (
            t in ("|", "&&", "||", ";")
            or (t == "<" and not _wild(nxt)  # m2: no network read
                and not nxt.startswith(("/dev/tcp/", "/dev/udp/")))
            or (t == ">&" and nxt in ("1", "2"))
            or (t in (">", ">>") and (nxt == "/dev/null" or _temp(nxt, repo)))
        ):
            if ">" in t:
                return (f"`{t} {nxt.translate(UNLIT)}` (a redirect outside the temp "
                        "folder)")
            return f"`{t} {nxt.translate(UNLIT)}`" if "<" in t else f"`{t}`"
    # (pipeline, command, words)
    rows: list[tuple[int, hook_shell._Cmd, list[str]]] = []
    loop: bool = False
    for p, pipe in enumerate(pipes):
        for c in pipe:
            m: list[str] = c.words
            while m and m[0] in TEAM_FLOW:
                loop = loop or m[0] in ("while", "do")
                m = m[1:]
            if m:
                rows.append((p, c, m))
    names: list[str] = [m[0].translate(UNLIT) for _, _, m in rows]
    copies: list[int] = [p for (p, _, _), n in zip(rows, names) if n in ("cp", "mv")]
    loop = loop or "for" in names
    for (p, c, m), n in zip(rows, names):
        w: list[str] = [x.translate(UNLIT) for x in m]
        if n == "for":
            if not (SAFE_NAME.fullmatch(w[1] if w[1:] else "")
                    and w[2:3] in ([], ["in"])):
                return f"{_team_cut(w[:2])} (a loop name it may not set)"
            continue
        if m[0] != "[" and _wild(m[0]):
            return f"`{w[0]}` (a command name the shell expands)"
        if hook_shell.ASSIGN.match(m[0]):
            return f"{_team_cut(w[:1])} (a VAR= word)"
        if "/" in n:
            return f"{_team_cut(w[:1])} (a command named by its path)"
        if c.bodies:
            return f"`{n}` with a heredoc or here-string"
        if n == "git" and "cd" in names:  # F2: git where cd went
            return "`git` after `cd` (use git -C <dir>)"
        write: bool = c.writes
        if _team_a(w, m):
            pass
        elif any(_wild(x) for x in m):
            x: str = next(x for x in m if _wild(x))
            return f"`{x.translate(UNLIT)}` (expanded by the shell)"
        elif n in ("tee", "cp", "mv", "mkdir", "touch"):
            if not _team_c(w, m, repo, cwd, "cd" in names):
                return f"{_team_cut(w)} (a write outside the temp folder)"
            write = n not in ("cp", "mv") or c.writes
        elif n == "xargs":
            if not _team_xargs(w, m):
                return _team_cut(w)
        elif not _team_b(w, repo, cwd):
            return _team_cut(w) + (
                " (a test run or rk command passes only as the line's first command)"
                if _team_pass(m, repo)
                else " (rk browser needs --who <your own name>)"
                if w[:2] == ["rk", "browser"] else ""
            )
        # F4: one cp / mv a line; any other write runs in a pipeline before it and
        # outside a loop (a pipeline's commands run at the same time)
        if write and copies and (loop or p >= copies[0]):
            return f"`{n}` (a write in a line with cp or mv)"
    return "" if len(copies) <= 1 else "a second cp or mv"


def _team_xargs(w: list[str], m: list[str]) -> bool:
    """xargs with known flags and a class A command (narrower than I8's A or B: the
    items xargs appends may be options, and only class A has no harmful one)."""
    i: int = 1
    while i < len(w) and w[i][:1] == "-" and w[i] != "-":
        o: str = w[i]
        i += 1
        if o == "--":
            break
        more, sure = hook_shell._option(
            o, hook_shell.WRAPPERS["xargs"], hook_shell.FLAGS["xargs"]
        )
        if not sure:
            return False
        i += more
    return i >= len(w) or (w[i] not in ("printf", "test", "[", "read", "command")
                           and _team_a(w[i:], m[i:]))


def _split_who(words: list[str]) -> tuple[list[str], list[str]]:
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
    any rk command, python3 / bash / sh / node on a script under a temp folder. rk run
    only without VAR= words (crit1 M3: the unsandboxed rk would read them, PYTHONPATH,
    LD_PRELOAD), and every word before its -- (-C: DB-277, --who: DB-287) one the
    shell does not expand. rk browser only with one --who that is not the lead's, no
    word expanded: without it the command takes the caller for the lead (D-711)."""
    assigned: bool = False
    while m and hook_shell.ASSIGN.match(m[0]):
        m = m[1:]
        assigned = True
    if not m or _wild(m[0]):
        return False
    n: str = hook_shell._name(m[0].translate(UNLIT), False)
    a: list[str] = m[1:]
    if n == "rk" and a[:1] == ["run"]:
        end: int = a.index("--") if "--" in a else len(a)
        return not assigned and not any(_wild(x) for x in a[1:end])
    if n == "rk" and a and (a[0] == "browser" or _wild(a[0])):
        who: list[str] = _split_who(a)[0]
        return not any(_wild(x) for x in a) and len(who) == 1 and (
            who[0] not in ("", "lead")
        )
    if n in ("rk", "pytest"):
        return True
    if n == "npm":
        return a[:1] == ["test"]
    i: int = 0
    if hook_shell.PY.fullmatch(n):
        while i < len(a) and re.fullmatch(r"-[IB]+", a[i]):
            i += 1
        if a[i:i + 2] in (["-m", "pytest"], ["-m", "unittest"]):
            return True
        pat: str = "test_*.py"
    elif n in ("bash", "sh"):
        pat = "test-*.sh"
    elif n == "node":
        pat = ""
    else:
        return False
    if i >= len(a):
        return False
    base: str = a[i].translate(UNLIT).rsplit("/", 1)[-1]
    return _temp(a[i], repo) or bool(
        pat and not _wild(a[i]) and fnmatch.fnmatchcase(base, pat)
    )
