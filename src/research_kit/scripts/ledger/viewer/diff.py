"""What git shows of an entry: the changes of its files and commits, for GET
/api/diff. git is only read.
"""

from __future__ import annotations

import functools
import hashlib
import os
import re
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, project, viewer

# ---- what git shows of an entry -----------------------------------------------------

DIFF_BLOCK_BYTES: int = 100_000
# all blocks of one /api/diff answer (DB-108 F5); git's own output is still read
# whole per commit (git.reading.run_git captures it)
DIFF_TOTAL_BYTES: int = 2_000_000
DIFF_OPTIONS: tuple[str, ...] = (
    "--no-color", "--no-textconv", "--no-ext-diff", "--relative", "-M",
    "--src-prefix=a/", "--dst-prefix=b/",
)
# lines of a file's diff that a rebase changes though the change is the same: which
# contents, how alike after a rename, where in the file
DIFF_PLACE: re.Pattern[bytes] = re.compile(
    rb"^(?:index |(?:dis)?similarity index |(@@) ).*", re.MULTILINE
)
Block = dict[str, object]  # the diff of one file, as the viewer gets it


def _usable(path: str) -> bool:
    """A recorded path git can take: relative, inside the repo, no NUL."""
    if not path or "\x00" in path:
        return False
    norm: Path = Path(os.path.normpath(path))
    # anchor: on Windows /x and C:x are not absolute, yet not inside the repo
    return not norm.anchor and norm.parts[:1] != ("..",)


def _diff_paths(
    files: list[dict[str, object]], skipped: dict[str, None]
) -> list[str]:
    """Git pathspecs for the recorded paths, including both sides of a rename; a
    path git cannot use is added to `skipped` instead (DB-108 F4, F7)."""
    paths: dict[str, None] = {}
    for file in files:
        keys: tuple[str, ...] = ("path", "old") if file["status"] == "R" else ("path",)
        for key in keys:
            path: object = file[key]
            if key == "old" and path == "":
                continue  # a rename without its old name: nothing to add
            if isinstance(path, str) and _usable(path):
                paths[f":(literal){path}"] = None
            else:
                skipped[repr(path)[1:-1] if path else '""'] = None
    return list(paths)


def _unescape(found: re.Match[bytes]) -> bytes:
    """One escape of git's C quoting; a newline and the like stay as written."""
    code: bytes = found[1]
    if len(code) == 3:
        return bytes([int(code, 8)])
    return {b'"': b'"', b"\\": b"\\", b"t": b"\t"}.get(code, found[0])


def _unquote_head(block: bytes) -> bytes:
    """`block` with the paths of its head lines as the files are named: git writes
    one with a quote, a backslash, a tab or a non-ASCII byte as a C string
    (core.quotePath switches off the last case only). The hunks stay as they are."""
    start, mark, hunks = block.partition(b"\n@@")
    start = re.sub(
        rb'"((?:[^"\\\n]|\\.)*)"',
        lambda m: re.sub(rb"\\([0-7]{3}|.)", _unescape, m[1]),
        start,
    )
    return start + mark + hunks


def _diff_blocks(raw: bytes, commit: str) -> list[Block]:
    """One block per file of git's output, its paths unquoted (`_unquote_head`), each
    cut at DIFF_BLOCK_BYTES on a character boundary: its UTF-8 form never exceeds
    the cap (DB-108 cap edge)."""
    blocks: list[Block] = []
    starts: list[int] = [
        m.start() for m in re.finditer(rb"^diff --git ", raw, re.MULTILINE)
    ]
    for start, end in zip(starts, starts[1:] + [len(raw)]):
        text: bytes = _unquote_head(raw[start:end])
        cut: int = min(len(text), DIFF_BLOCK_BYTES)
        while 0 < cut < len(text) and text[cut] & 0xC0 == 0x80:
            cut -= 1  # text[cut] continues a character begun before the cut
        patch: str = text[:cut].decode("utf-8", errors="replace")
        # a byte that is no UTF-8 grew to a 3-byte U+FFFD: cut again, whole chars
        patch = patch.encode("utf-8")[:DIFF_BLOCK_BYTES].decode("utf-8", "ignore")
        blocks.append({
            "commit": commit,
            "header": patch.partition("\n")[0],
            "patch": patch,
            "truncated": len(text) > DIFF_BLOCK_BYTES,
        })
    return blocks


def _size(block: Block) -> int:
    """The bytes of a block that count for DIFF_TOTAL_BYTES."""
    return len(str(block["patch"]).encode("utf-8"))


def _diff_changes(raw: bytes) -> list[bytes]:
    """A fingerprint of the change in each block of `_diff_blocks`: its path, status
    and hunks, not where in the file they are. A binary file has no hunks: there the
    `index` line, which names both contents, counts too."""
    out: list[bytes] = []
    for text in re.split(rb"^(?=diff --git )", raw, flags=re.MULTILINE)[1:]:
        if not re.search(rb"^Binary files ", text, re.MULTILINE):
            text = DIFF_PLACE.sub(rb"\1", text)
        out.append(hashlib.sha256(text).digest())
    return out


def _unlanded(repo: Path, commits: list[str]) -> dict[str, list[str]]:
    """Commit -> its parents, for `commits` and all before them that the base branch
    does not have; {} when git cannot tell (no such branch here, an unreadable
    config)."""
    try:
        base: str = git.commits.base_branch(repo)
    except ledger.errors.LedgerError:
        return {}
    r = project.git_call.run_git(repo, [
        "log", "--no-show-signature", "--format=%H %P", *commits, f"^{base}", "--",
    ]) if commits else None  # fmt: skip
    if r is None or r.returncode != 0:
        return {}
    lines: list[str] = r.stdout.decode("ascii", "replace").splitlines()
    return {line.split()[0]: line.split()[1:] for line in lines}


def _history(parents: dict[str, list[str]], commit: str) -> set[str]:
    """`commit` and all that it comes after, as far as `parents` goes."""
    out: set[str] = set()
    todo: list[str] = [commit]
    while todo:
        cur: str = todo.pop()
        if cur not in out:
            out.add(cur)
            todo += parents.get(cur, [])
    return out


def _outside(repo: Path, later: str, old: str) -> bool:
    """Whether `later`, a commit of the base branch, is not in the history of `old`;
    False when git cannot tell."""
    r = project.git_call.run_git(repo, [
        "log", "--no-show-signature", "-n", "1", "--format=%H", later, f"^{old}", "--",
    ])  # fmt: skip
    return bool(r and r.returncode == 0 and r.stdout.strip())


def _dates(repo: Path, commits: list[str]) -> dict[str, int]:
    """Each commit's own committer date (%ct, in seconds); {} when git cannot say
    for every one of them (then nothing here sorts by guesswork)."""
    if not commits:
        return {}
    r = project.git_call.run_git(
        repo, ["log", "--no-walk", "--format=%H %ct", *commits, "--"]
    )
    if r is None or r.returncode != 0:
        return {}
    got: dict[str, int] = {}
    for line in r.stdout.decode("ascii", "replace").splitlines():
        parts: list[str] = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            got[parts[0]] = int(parts[1])
    out: dict[str, int] = {}
    for c in commits:
        full: str | None = next((h for h in got if h.startswith(c.lower())), None)
        if full is None:
            return {}
        out[c] = got[full]
    return out


def _held_later(
    repo: Path, done: list[tuple[str, list[bytes]]]
) -> tuple[dict[tuple[str, bytes], str], bool]:
    """(commit, change) -> the later commit in `done` that has the same change, when
    the base branch does not have the commit and neither of the two comes after the
    other in git: what a rebase leaves; and whether each of them is as old as its
    later commit, so that git knows no order. On one line of history the work was
    undone and done again: not in here. A commit on the base is work that landed and
    counts as the later one; else the dates decide, not the order of the list
    (DB-412), which only equal dates keep."""
    dates: dict[str, int] = _dates(repo, [c for c, _ in done])
    parents: dict[str, list[str]] = _unlanded(repo, [c for c, _ in done])
    full: dict[str, str] = {
        c: h for c, _ in done for h in parents if h.startswith(c.lower())
    }
    # sorted is stable: equal dates keep the order of the list, as no dates do
    done = sorted(done, key=lambda cc: (cc[0] not in full, dates.get(cc[0], 0)))
    history = functools.cache(functools.partial(_history, parents))
    outside = functools.cache(functools.partial(_outside, repo))
    out: dict[tuple[str, bytes], str] = {}
    holders: dict[bytes, list[str]] = {}  # those that show the change, next one first
    for commit, changes in reversed(done):
        old: str | None = full.get(commit)
        for change in changes:
            twin: str | None = next((
                later for later in holders.get(change, [])
                if old and old not in history(full.get(later, later))
                and full.get(later, later) not in history(old)
                and (later in full or outside(later, old))  # `parents` ends at base
            ), None)
            if twin:
                out[commit, change] = twin
            else:
                holders.setdefault(change, []).insert(0, commit)
    return out, bool(dates) and all(
        twin in full and dates[c] == dates[twin] for (c, _), twin in out.items()
    )


def _rebased(again: dict[tuple[str, bytes], str], tied: bool) -> str:
    """The note on the changes that `_held_later` found, oldest first: `again` was
    filled from the newest commit on. `tied`: no order is named (DB-412, the user's
    wording in T-1012)."""
    old: str = ", ".join(dict.fromkeys(c for c, _ in reversed(again)))
    new: list[str] = list(dict.fromkeys(reversed(again.values())))
    same: str = (
        f"{', '.join(new)} hold{'s' * (len(new) == 1)} the same change (rebased)"
    )
    if tied:
        return f"{old} left out, {same}; same second, no order between them"
    return f"{old} left out where {same}"


class _Diff:
    """What git shows of the commits of an entry, or of its branch when it has none."""

    def __init__(self, repo: Path, entry: core.entry.Entry) -> None:
        """Asks git for all of it, but where git cannot be used at all."""
        self.repo: Path = repo
        self.entry: core.entry.Entry = entry
        self.source: str = "none"
        self.files: list[Block] = []
        self.missing: list[str] = []  # commits git does not have
        self.skipped: dict[str, None] = {}  # paths git cannot use (DB-108 F4, F7)
        self.notes: list[str] = []
        if note := project.git_call.skip_reason(repo):
            self.notes.append(note)
        elif entry.commits:
            self._read_commits()
        elif entry.branch:
            self._read_branch(entry.branch)

    def data(self) -> viewer.answers.Data:
        """The answer of /api/diff."""
        if self.skipped:
            self.notes.insert(
                0, "skipped recorded paths git cannot use: " + ", ".join(self.skipped)
            )
        return {
            "id": self.entry.id, "source": self.source, "files": self.files,
            "missing": self.missing, "note": "; ".join(self.notes),
        }

    def _read_commits(self) -> None:
        """The changes of each commit; one that a later commit has too is left out."""
        self.source = "commits"
        done: list[tuple[str, list[bytes]]] = []  # commit, change of each block
        blocks: list[list[Block]] = []
        for commit in self.entry.commits:
            raw: bytes | None = self._patch(commit)
            if raw is not None:
                done.append((commit, _diff_changes(raw)))
                blocks.append(_diff_blocks(raw, commit))
        every: list[Block] = [b for found in blocks for b in found]
        again, tied = _held_later(self.repo, done)
        once: list[Block] = [
            b
            for (commit, changes), found in zip(done, blocks)
            for b, change in zip(found, changes)
            if (commit, change) not in again
        ]
        if again and sum(map(_size, once)) > DIFF_TOTAL_BYTES:
            again, once = {}, every  # the later commit may be behind the cut
        self._add(once)
        if again:
            self.notes.append(_rebased(again, tied))

    def _patch(self, commit: str) -> bytes | None:
        """What git shows of `commit` in the recorded files; None when it does not have
        the commit (then `missing` names it) or can use none of the paths."""
        if not ledger.constants.HASH_RE.fullmatch(commit):
            self.missing.append(commit)
            return None
        selected: list[dict[str, object]] = [
            f for f in self.entry.files if f["commit"] == commit
        ] or self.entry.files
        paths: list[str] = _diff_paths(selected, self.skipped)
        if selected and not paths:
            return None  # an unusable recorded path must not select the whole commit
        result = project.git_call.run_git(self.repo, [
            "show", "--format=", "--patch", "--diff-merges=first-parent",
            *DIFF_OPTIONS, commit, "--", *paths,
        ])  # fmt: skip
        if result is None or result.returncode != 0:
            self.missing.append(commit)
            return None
        return result.stdout

    def _read_branch(self, branch: str) -> None:
        """The changes of `branch` since it left the base branch."""
        ref: str = f"refs/heads/{branch}"
        exists = (
            project.git_call.run_git(
                self.repo, ["rev-parse", "--verify", "--quiet", ref]
            )
            if ledger.constants.GITNAME_RE.fullmatch(branch)
            else None
        )
        if exists is None or exists.returncode != 0:
            self.notes.append(f"branch {branch} not found")
            return
        base: str = git.commits.base_branch(self.repo)
        self.source = "branch"
        paths: list[str] = _diff_paths(self.entry.files, self.skipped)
        if self.entry.files and not paths:
            return  # as in _patch: not the whole branch instead
        result = project.git_call.run_git(
            self.repo, ["diff", *DIFF_OPTIONS, f"{base}...{ref}", "--", *paths]
        )
        if result is None or result.returncode != 0:  # DB-108 F3
            self.notes.append(f"git cannot diff {base}...{branch}")
        else:
            self._add(_diff_blocks(result.stdout, ""))

    def _add(self, blocks: list[Block]) -> None:
        """Adds `blocks` while the answer stays within DIFF_TOTAL_BYTES: the first that
        does not fit and all after it are left out, and a note says so."""
        used: int = 0
        for b in blocks:
            used += _size(b)
            if used > DIFF_TOTAL_BYTES:
                self.notes.append(
                    f"diff cut: more changes than {DIFF_TOTAL_BYTES} bytes; "
                    f"{len(self.files)} files shown"
                )
                return
            self.files.append(b)


def payload(repo: Path, query: str) -> viewer.answers.Answer:
    """/api/diff: `?id=<ID>`, what git shows of that entry."""
    eid: str = viewer.answers.one_value(
        viewer.answers.parse_query(query), "id", viewer.answers.ENTRY_ID.fullmatch,
        "expected one entry id", needed=True
    )
    entry: core.entry.Entry | None = viewer.entries.some(repo, [eid]).get(eid)
    if entry is None:
        return 404, {"error": f"no such entry {eid}"}
    return 200, _Diff(repo, entry).data()
