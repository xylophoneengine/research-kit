"""What a git commit on a line would hold: never the ledger alone, and its task named.

`Commits` follows the commands of the line; `_commit_paths` and `_add_paths` read the
words of git commit and git add. A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import contextlib
import os
import re
import time
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import hook, ledger
from research_kit.scripts.hook import guard
from research_kit.scripts.ledger import git

# ---- constants: the commit guard ----------------------------------------------------

COMMIT_DENY: str = (
    "This commit would hold only the ledger (pm/ledger.jsonl, pm/ledger/). The ledger "
    "is never committed alone: leave it as it is and commit it together with the next "
    "work commit. If a git pull stops over it, run the same pull with --autostash."
)
COMMIT_TIME: float = 3.0  # seconds all git calls of the commit guard share on a line
# what a commit that names no task adds to the call (Commits._task, D-645); an id in
# its first line and in the branch t/T-n by the rule of the commit-msg hook
# (git.commit_hook.HOOK):
# T-5 and T-5-fix, not T-5x and X-T-5
COMMIT_HINT: str = "this commit names no task: rk trail --settle <hash>=T-<n>|none"
TASK_ID: str = r"T-[1-9][0-9]*(?![A-Za-z0-9])"
# The guard refuses only what it understands whole: with an option, a variable or a
# config key that is not listed here, other files may go in, so the commit passes. Left
# out on purpose: --amend, --dry-run, --patch, --interactive, and git add's --force,
# --chmod and --renormalize.
# git commit options: those that take the next word, and those that take none
COMMIT_VALUE: tuple[str, ...] = (
    "--message", "--file", "--author", "--date", "--reuse-message",
    "--reedit-message", "--fixup", "--squash", "--template", "--cleanup", "--trailer",
)
COMMIT_FLAGS: tuple[str, ...] = (
    "--all", "--include", "--only", "--quiet", "--verbose", "--signoff", "--no-signoff",
    "--verify", "--no-verify", "--edit", "--no-edit", "--allow-empty",
    "--allow-empty-message", "--gpg-sign", "--no-gpg-sign", "--status", "--no-status",
    "--untracked-files", "--reset-author", "--no-post-rewrite",
)
COMMIT_LETTERS: str = "aioqvsne"  # its short options without a value
COMMIT_VALUE_LETTERS: str = "mFCctSu"  # with one; -S and -u only in the same word
ADD_FLAGS: tuple[str, ...] = (  # git add
    "--all", "--no-ignore-removal", "--update", "--verbose", "--ignore-errors",
)
GIT_FLAGS: frozenset[str] = frozenset({  # git, before the subcommand
    "-C", "-c", "-P", "-p", "--no-pager", "--paginate", "--no-optional-locks",
})
GIT_KEYS: tuple[str, ...] = (  # git -c, the start of the key
    "advice.", "author.", "color.", "commit.", "committer.", "gc.", "gpg.", "user.",
)
# what git keeps while a merge, cherry-pick, revert, rebase or am is unfinished
# (REBASE_HEAD is not there after a rebase --exec that failed, nor in an am)
GIT_BUSY: tuple[str, ...] = (
    "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply",
)
# commands that change no file git could commit (with TEXT_ONLY and CD_WORDS)
QUIET: frozenset[str] = frozenset({
    "[", "date", "export", "pwd", "set", "sleep", "test", "which",
})

# ---- the words of git add and git commit --------------------------------------------


class _CommitOption(NamedTuple):
    """One word of options of a git commit: whether -a and -i are in it, the option that
    has a value ("": none; a letter or --name) and that value (None: the next word)."""

    every: bool
    include: bool
    name: str = ""
    value: str | None = ""


class _CommitWords(NamedTuple):
    """The words of a git commit: -a, -i, its paths, its options with their values."""

    every: bool
    include: bool
    paths: list[str]
    values: list[tuple[str, str]]


def _commit_paths(words: list[str]) -> _CommitWords | None:
    """`git commit <words>`, read; None with an option that is not known (COMMIT_FLAGS,
    COMMIT_VALUE)."""
    every: bool = False
    include: bool = False
    paths: list[str] = []
    values: list[tuple[str, str]] = []
    i: int = 0
    while i < len(words):
        w: str = words[i]
        i += 1
        if w == "--":
            paths += words[i:]
            break
        if w[:1] != "-" or w == "-":
            paths.append(w)
            continue
        o: _CommitOption | None = _commit_option(w)
        if o is None:
            return None
        every = every or o.every
        include = include or o.include
        if o.name:
            values.append(
                (o.name, "".join(words[i:i + 1]) if o.value is None else o.value)
            )
            i += 1 if o.value is None else 0
    return _CommitWords(every, include, paths, values)


def _commit_option(w: str) -> _CommitOption | None:
    """The options in the word `w`; None when one is not known."""
    if w[:2] == "--":
        if not guard.shell.is_long(w, COMMIT_FLAGS + COMMIT_VALUE):
            return None
        every: bool = guard.shell.is_long(w, ("--all",))
        include: bool = guard.shell.is_long(w, ("--include",))
        if not guard.shell.is_long(w, COMMIT_VALUE):
            return _CommitOption(every, include)
        name, own, value = w.partition("=")
        return _CommitOption(every, include, name, value if own else None)
    for j, letter in enumerate(w[1:], 2):
        if letter in COMMIT_VALUE_LETTERS:  # its value: the rest, else the next word
            flags: str = w[1:j]
            rest: str | None = w[j:] or ("" if letter in "Su" else None)
            return _CommitOption("a" in flags, "i" in flags, letter, rest)
        if letter not in COMMIT_LETTERS:
            return None
    return _CommitOption("a" in w, "i" in w)


def _commit_text(
    vals: list[tuple[str, str]], bodies: list[str], said: str | None
) -> str:
    """The message that the options `vals` of a git commit (_commit_paths) give, its
    trailers last: -m, and -F with the one heredoc of `bodies`; `said`: doc_sub. ""
    when the line does not show it: an editor, a file, another commit's message, a
    word the shell still changes. ponytail: a $ in single quotes counts as one."""
    text: list[str] = []
    ends: list[str] = []
    for name, value in vals:
        if name == "m" or guard.shell.is_long(name, ("--message", "--trailer")):
            if "$" in value or (said is None and hook.constants.SUB in value):
                return ""
            value = value.replace(hook.constants.SUB, said or "")
            # git takes Task=T-7 too
            if name != "m" and guard.shell.is_long(name, ("--trailer",)):
                ends.append(value.replace("=", ":", 1))
            else:
                text.append(value)
        elif name == "F" or guard.shell.is_long(name, ("--file",)):
            body: str | None = _doc_text(bodies[0]) if len(bodies) == 1 else None
            if body is None:
                return ""
            text.append(body)
        # they take a -m beside them
        elif guard.shell.is_long(name, ("--fixup", "--squash")):
            return ""
    return "\n\n".join([*text, *ends]) if text else ""


def _doc_text(body: str) -> str | None:
    """A heredoc or here-string as its command gets it; None when the shell may change
    it first (an unquoted end word, <<-)."""
    if isinstance(body, guard.lexer.Raw) or not re.search(
        rf"[$`\\\t{hook.constants.SUB}]", body
    ):
        return body
    return None


def doc_sub(top: str, inner: list[guard.shell.Cmd]) -> str | None:
    """What the one $( ) of the line `top` gives, `inner` its commands, when it only
    shows a heredoc: git commit -m "$(cat <<'EOF' ...)". ponytail: None with a second
    $( ), backtick or ${ } on the line, since a SUB does not say which one it is."""
    if (
        top.count(hook.constants.SUB) != 1
        or len(inner) != 1
        or inner[0].words != ["cat"]
        or (inner[0].reads or inner[0].targets or len(inner[0].bodies) != 1)
    ):
        return None
    return _doc_text(inner[0].bodies[0])


def _add_paths(words: list[str]) -> tuple[list[str], bool] | None:
    """(the paths, whether untracked files count) of `git add <words>`; no path: it
    adds nothing. None with an option that is not known (ADD_FLAGS) and for a path the
    shell still changes."""
    ops: list[str] = []
    whole: bool = False
    new: bool = True
    for k, w in enumerate(words):
        if w == "--":
            ops += words[k + 1:]
            break
        if w[:2] == "--":
            if not guard.shell.is_long(w, ADD_FLAGS):
                return None
            if guard.shell.is_long(w, ("--all", "--no-ignore-removal")):
                whole = True
            elif guard.shell.is_long(w, ("--update",)):
                whole, new = True, False
        elif w[:1] == "-" and w != "-":
            if any(ch not in "Auv" for ch in w[1:]):
                return None
            whole = whole or "A" in w or "u" in w
            new = new and "u" not in w
        else:
            ops.append(w)
    if any(hook.constants.SHELL_WORD.search(p) for p in ops):
        return None
    return ops or ([":/"] if whole else []), new


# ---- the commit guard ---------------------------------------------------------------


def _is_ledger(name: str) -> bool:
    """Whether the file `name`, as git names it, is part of the ledger, which no commit
    holds alone."""
    # ponytail: a ledger in a subfolder of the git repo is not watched; compare with
    # that folder's name when a project keeps one there
    return name == ledger.constants.LEDGER_REL or name.startswith(
        f"{ledger.constants.DIR_REL}/"
    )


def _ledger_alone(files: set[str], tree: dict[str, str]) -> bool:
    """Whether a commit of `files` would hold the ledger and nothing else, and does not
    only take it out of git (`tree`: the changes in the repo)."""
    return (
        bool(files)
        and all(map(_is_ledger, files))
        and any(tree.get(n, "")[:1] != "D" for n in files)
    )


class _Held(NamedTuple):
    """What a git commit would hold, without what an earlier one of the line took."""

    files: set[str]
    again: bool  # a staged file has another change, for a later commit
    ledger: bool  # it holds the ledger alone, and does not take it out of git


class Commits:
    """What the git commits of a line would hold, followed along the line. `alone`: one
    would hold only the ledger; `untold`: one names no task (the hint)."""

    def __init__(self, call: hook.base.Call) -> None:
        """Nothing has run yet. `call` runs git."""
        self.call: hook.base.Call = call
        self.alone: bool = False
        self.untold: bool = False
        # what the git adds take: folder, paths, new files too
        self.added: list[tuple[str, list[str], bool]] = []
        self.logged: bool = False  # an rk command writes the ledger
        self.taken: set[str] = set()  # what earlier commits of the line took
        # these two are also set where another command of the line makes them true
        self.unsure: bool = False  # files or the index may have changed unseen
        self.switched: bool = False  # the branch may be another by now
        self.by: float = 0.0  # when the guard's time on this line ends
        self.places: dict[str, tuple[str, str] | None] = {}  # _place's answers

    def ran(self, c: guard.shell.Cmd, win: bool, cwd: str) -> None:
        """What command `c`, run in `cwd`, means for a later git commit on the line: an
        rk command may have written the ledger; one that may have changed another file,
        or the index, makes that commit unknown."""
        name: str = guard.shell.command_name(c.argv[0], win) if c.argv else ""
        # only a line with rk loads the ledger's constants
        rk: str = "".join(c.argv[1:2]) if name == "rk" else ""
        if rk and rk in ledger.constants.RK_LOGS and (
            c.argv[1:3] != ["add", "stage"]  # it may write the stage's folder
        ):
            self.logged = True
            self.taken -= set(filter(_is_ledger, self.taken))
        elif rk and rk in ledger.constants.RK_READS:
            pass
        elif self._may_change(name, c.argv, win):
            self.unsure = True
        for f in guard.effects.written_files(c, win):
            if f.isdigit() or f == "-" or f.startswith("/dev/"):
                continue  # >&2, >&-, >/dev/null
            if (
                not guard.shell.is_absolute(f)
                or hook.constants.SHELL_WORD.search(f)
                or not guard.team.in_temp(f)
                or (not cwd or guard.team.in_repo(f, cwd))
            ):
                self.unsure = True

    @staticmethod
    def _may_change(name: str, argv: list[str], win: bool) -> bool:
        """The command `name` may change a file, the index, or where git looks for them;
        redirections are not looked at."""
        if not (
            guard.shell.text_only(argv, win) or name in guard.effects.CD_WORDS
            or name in QUIET
        ):
            return True
        if name == "git":  # git diff --output=<file>
            return any(guard.shell.is_long(w, ("--output",)) for w in argv[1:])
        return name == "export" and any(
            w.startswith("GIT_") or hook.constants.SHELL_WORD.search(w.split("=", 1)[0])
            for w in argv[1:]
        )

    def add(self, words: list[str], cwd: str, fed: bool) -> None:
        """`git add <words>` in `cwd`; `fed`: xargs adds words to it."""
        specs: tuple[list[str], bool] | None = _add_paths(words)
        if specs is None or fed or not cwd:
            self.unsure = True
        elif specs[0]:
            self.added.append((cwd, *specs))

    def commit(
        self, words: list[str], cwd: str, fed: bool,
        texts: tuple[list[str], str | None] | None,
    ) -> None:
        """`git commit <words>` in `cwd`: sets `untold` (_task; `texts`: Judge.texts),
        and `alone` when it would hold the ledger and nothing else. After a commit whose
        files are not known, no later one of the line is either."""
        with contextlib.suppress(Exception):  # a hint never makes a commit ask
            self._task(words, cwd, fed, texts)
        held: _Held | None = None if self.unsure else self._holds(words, cwd, fed)
        self.unsure = held is None or held.again
        if held is not None:
            self.taken |= held.files
            self.alone = self.alone or held.ledger

    def _holds(self, words: list[str], cwd: str, fed: bool) -> _Held | None:
        """What `git commit <words>` in `cwd` would hold, counting what is staged, what
        -a or its paths take, and what git adds before it on the line stage. None, not
        known: an amend, an unknown option, folder or path, a repo without a ledger or
        with a merge, cherry-pick, revert, rebase or am unfinished, a git that cannot
        tell."""
        got: _CommitWords | None = _commit_paths(words)
        if got is None or not cwd or fed or any(
            hook.constants.SHELL_WORD.search(p) for p in got.paths
        ):
            return None
        place: tuple[str, str] | None = self._place(cwd)
        if place is None or not ledger.project.place.has_ledger(Path(place[0])):
            return None
        tree: dict[str, str] | None = guard.effects.git_changes(
            self.call, cwd, [":/"], self.by
        )
        if tree is None:  # a slow git: not asked again for each git add
            return None
        found: tuple[set[str], set[str]] | None = self._files(got, cwd, tree)
        if found is None:
            return None
        files: set[str] = found[0] - self.taken
        return _Held(
            files,
            again=any(tree.get(n, "  ")[1] != " " for n in files - found[1]),
            ledger=_ledger_alone(files, tree),
        )

    def _files(
        self, got: _CommitWords, cwd: str, tree: dict[str, str]
    ) -> tuple[set[str], set[str]] | None:
        """(the files the commit `got` holds, those of them it takes as they are in the
        working tree); `tree`: every change in the repo. None when git cannot tell."""
        added: set[str] = set()
        for at, specs, new in self.added:
            more: set[str] | None = self._takes(at, specs, new)
            if more is None:
                return None
            added |= more
        files: set[str] = {n for n, xy in tree.items() if xy[0] != " "} | added
        if not (got.every or got.paths):
            return files, added
        paths: list[str] = got.paths or [":/"]
        named: set[str] | None = self._takes(cwd, paths, False)
        now: dict[str, str] | None = guard.effects.git_changes(
            self.call, cwd, paths, self.by, bool(got.paths)
        )
        if named is None or now is None:
            return None
        if got.paths and not got.include:  # the paths alone, staged or not
            files &= set(now)
        return files | named, added | named

    def _takes(self, cwd: str, paths: list[str], new: bool) -> set[str] | None:
        """The files whose changes git takes from the working tree for `paths` in
        `cwd` (`new`: untracked ones too), with the ledger an rk command of the line
        writes; None when git cannot tell."""
        got: dict[str, str] | None = guard.effects.git_changes(
            self.call, cwd, paths, self.by, new
        )
        if got is None:
            return None
        out: set[str] = {n for n, xy in got.items() if xy[1] != " "}
        # with a changed ledger file among them, more of them change no answer
        if self.logged and not any(map(_is_ledger, out)):
            rc, ls = guard.effects.git_out(
                self.call, cwd, ["ls-files", "--full-name", "-z", "--", *paths], self.by
            )
            if rc != 0:
                return None
            out |= set(filter(_is_ledger, ls.split("\0")))
        return out

    def _place(self, cwd: str) -> tuple[str, str] | None:
        """(the top folder of the git repo at `cwd`, its file HEAD), asked once a line;
        None while a merge, cherry-pick, revert, rebase or am is unfinished, and where
        git cannot tell."""
        if cwd not in self.places:
            self.by = self.by or time.monotonic() + COMMIT_TIME
            rc, out = guard.effects.git_out(self.call, cwd, ["rev-parse",
                                                             "--show-toplevel", *(
                w for name in ("HEAD", *GIT_BUSY) for w in ("--git-path", name)
            )], self.by)
            top, *files = out.splitlines() or [""]
            head, *busy = [os.path.join(cwd, p) for p in files] or [""]
            known: bool = rc == 0 and not any(os.path.exists(p) for p in busy)
            self.places[cwd] = (top, head) if known else None
        return self.places[cwd]

    def _task(
        self, words: list[str], cwd: str, fed: bool,
        texts: tuple[list[str], str | None] | None,
    ) -> None:
        """`git commit <words>` in `cwd`: sets `untold` when it names no task: no id in
        the first line of its message, no Task: line, no branch t/T-n. No opinion
        where the line does not show the message, on an amend, in a repo without a
        ledger, and where _place has none."""
        got: _CommitWords | None = _commit_paths(words)
        if got is None or not cwd or fed or texts is None:
            return
        text: str = _commit_text(got.values, *texts)
        first: str = next((ln for ln in text.split("\n") if ln.strip()), "")
        if not first or re.search(rf"(?<![A-Za-z0-9-]){TASK_ID}", first):
            return
        # for TASK_LINE, which has no copy here
        if re.search(git.commit_hook.TASK_LINE, text, re.M):
            return
        place: tuple[str, str] | None = None if self.switched else self._place(cwd)
        if place is None or hook.base.ledger_root(place[0]) is None:
            return
        try:
            head: str = Path(place[1]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        # .invalid: a repo whose branches are not in files (reftable) hides them so
        branch: str = head.strip().removeprefix("ref: refs/heads/")
        self.untold = self.untold or not (
            branch == ".invalid" or git.commit_hook.task_of(branch)
        )
