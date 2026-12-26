# Development

[Back to the README](../README.md)

## Layout

- `src/research_kit/`: the `rk` package: the core modules
  (`scripts/`, with the hooks' rules behind `rk hook <event>`), the `AGENTS.md`,
  kind and task-brief templates (`template/`), the long texts that `rk guide
  <topic>` prints (`guides/`), the capability files for each harness
  (`adapters/`: `claude-code.json`, `codex.json`, `opencode.json`, `vibe.json`, `none.json`), the tools shipped with rk
  (`tools/`: `waste.sh` and the Zotero preflight), the viewer (`ui/`, built bundle
  in `ui/dist/`; its sources and their tests, `*.test.ts`, do not ship) and `VERSION`.
- `adapters/plugin/`: the plugin for all four tools. It holds all three manifests
  (`.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` and the root
  `plugin.json`, which Mistral Vibe reads and which also points Codex at its hooks
  file), the hook launcher `hooks/rk-hook.sh`
  (every hook runs it) with `hooks/hooks.json` (Claude Code),
  `hooks/codex-hooks.json` (Codex) and `ai.mistral.vibe/hooks.toml` (Vibe), each
  setting `RK_HARNESS` for its tool (opencode loads `opencode/research-kit.js`), short
  skills that point at `rk guide <topic>` (Zotero and the commands included) and
  agents. It holds no copy of the core; it calls `rk`. The root
  `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json` point
  the two marketplaces at this folder.
- `scripts/`: the repo's own tools, such as the release gate and the git hooks.
- `tests/`: every test but the viewer's, with its helpers, sample data and golden
  files: the suites of `rk` and of `scripts/`, those of the plugin (`hooks/`,
  `opencode/`) and the scenario suite (`scenarios/`). `test_stand_in.py` knows the
  way to the code under test, always this clone's. Run a suite from any folder:
  `python3 -I tests/test_ledger.py`, `bash tests/hooks/test-rk-hook.sh`.

[Rules for code](#rules-for-code) says how the code in these folders is written.

Try a local change without installing: Claude Code
`claude --plugin-dir adapters/plugin`; Codex `codex plugin marketplace add <path
of the clone>`, then `codex plugin add research-kit@research-kit`. opencode and
Mistral Vibe link to a clone anyway: point the link at yours ([install](install.md)).
The viewer needs only Python to run; npm is needed only to rebuild it from
`src/research_kit/ui/`.

## Rules for code

rk was once one file of nearly 9,000 lines. Cutting it into twenty files made twenty large
files: the functions inside were as long as before. These rules are what helped. They
hold for people and for agents; an order to an agent that writes code names them.

**A function is a few steps with names.** It checks, builds, stores and prints, and each
step is a function of its own. At most 10 branches and about 60 lines; only a list of
options or a table may be longer. `rk add`, shortened:

```python
clean, kind = check(new, types)         # refuses what is no entry
event = build(clean, kind, state)       # the line for the ledger
state = persistence.writing.append(repo, event)  # writes it
say_receipt(state, event)               # what was logged, and what may follow
```

**Many cases are a table, not a chain of `if`.** The delete guard knows some thirty
programs. Each is one line that names the function which judges it, so a new program is
a line and a function, and nobody reads the other twenty-nine:

```python
GIT: dict[str, Callable[..., None]] = {
    "clean": Judge.git_delete,
    "worktree": Judge.git_worktree,
}
```

Where the cases differ in several places, each is a small class with the same steps:
`rk start`, `rk close` and `rk land` are three classes that share check, events and
receipt.

**Values that belong together travel as one object.** A nested function that needs half of
the outer one's variables, or five arguments that always go together, ask for a class or
a `NamedTuple`. No name of a module changes while rk runs: what one call knows is
handed on. A function stays a function where no state is kept.

**A file holds one subject, a folder one kind of work.** Files that change the ledger stand
in `operations/entries` and `operations/stages`; `reports`, `search` and `trace` only read it; `core` uses
none of them, but for one question to git. A file past about 900 lines most often holds two subjects: cut it where
its own headings already part it. A name with an underscore is used in its own file only.

**An import names the place, the call names the way.** Imports stand at the top. The last
name of an import line is one layer above what is used, as in `np.linalg.norm`. No `as`,
no list of functions:

```python
from research_kit.scripts.ledger import core

state = core.entry_types.fold.fold(events)
```

**Every parameter and result has a real type.** `Any` is none: use the type, or `object` for
a value that is checked first. No `# type: ignore` for a fault of ours.

**A docstring says what the name does not:** what comes back and what is refused, in a
sentence. A comment gives a reason; the number of an entry alone is no reason. In a long
file, bars `# ---- name ----` part it.

**One change does one thing.** Rewriting code and changing what it does are two commits: the
first can then be proven by comparing old and new (`scripts/same_rk.py`), the second by a
test that was red before. A shell line is only judged in a test of the guard, never run.

The gate checks what a tool can check: branches, length, types, missing docstrings of
public names and names that change while rk runs. The settings are in `pyproject.toml`,
with the list of older files that do not hold the rules yet. A file that is
rewritten leaves that list; no file is added to it. The rest is what a reviewer looks for.

## A dev rk under Codex, opencode and Vibe

Codex and opencode run the hooks away from your shell, so a dev `rk` that is only
first on your shell's PATH is not the one that runs.

- Codex builds PATH for its hooks and for the model's shell calls from your
  login-shell snapshot: a PATH shim is ignored and the installed `rk` runs. Test a
  dev `rk` by installing the clone as your `rk` (`uv tool install --force /path/to/research-kit`,
  see [install](install.md)), then check the version the session start block shows.
- opencode runs the plugin in its background service, which has its own
  environment: put the dev `rk` on that service's PATH or name it in `RK_BIN`, and
  run `opencode service restart` after changing the plugin or that environment.
- Vibe runs the hooks with the environment of the terminal that started it: a dev
  `rk` first on that PATH, or named in `RK_BIN`, is the one the hooks run. The
  model's shell is a login shell, so a profile that puts `~/.local/bin` first gives
  it the installed `rk`, and a plain `rk` ignores `RK_BIN`: check `command -v rk`
  in the model's shell. A session keeps the plugin files it started with: start a
  new one after changing the plugin.

## Tests and the release gate

```
git config core.hooksPath scripts/githooks   # once per clone: pushes run the checks
bash scripts/release_check.sh                # the release gate by hand
bash tests/test-release-check.sh             # tests for the gate
```

The gate stops at the first failure: plugin and `rk` versions differ or were
not bumped; a changed template without a new stamp; an `AGENTS.md` over 24 KiB as
`rk` writes it for any setup (git policy, mode, pm setting), without the lines `rk init`
adds to the appendix; a plugin file, README or guide page that names a core file by
path; a scan of what a push publishes for personal data (home paths, email
addresses, secrets); any test suite under `tests/`, or one outside it; `claude plugin validate`.

The docs name commands, never core module files: write `rk caps` or
`rk guide`, not the file behind it. Besides the test suites, the gate runs the
plain-shell proof: a scenario that runs a stage from open to stage-close with a
sign-off under `RK_HARNESS=none` in a temp repo and checks that `rk caps` shows
every guard as advisory; a scan that fails when a Claude Code tool name
appears in the template, the kind files or `rk guide <topic> --for none`; and the
size check above. The template itself may be over 24 KiB: it holds the rules of
every setup, a repo gets only its own.

The gate also runs `ruff check` (style and simple mistakes) and `pyrefly check`
(wrong types, names that do not exist) over the program code, test files left
out, with the settings in `pyproject.toml`; both commands run by hand from the
repo root. GitHub runs them at every push of `dev`, with ruff 0.17.3 and
pyrefly 1.4.1. A tool that is not on the `PATH` (a git client with a window has
a shorter one than a terminal) is skipped with a warning: the gate passes, and
writes no pass stamp. pyrefly reads the code as it runs on macOS, on GitHub also
as on Linux; lines that only Windows reaches are not checked.

Test suites run side by side, as many at a time as the machine has CPUs (at
most 6). `RK_GATE_JOBS=1` runs them one after another; a larger whole number
sets the count (not capped). `0` and a number with a leading zero are refused.
A failing suite shows its whole output and stops the others. When every suite
passed, the gate leaves a suite marker in `.git/rk-gate/` named by the tip's
tree, the tools that ran the suites and the gate script; a later run on the
same tree with the same tools (a release merge has `dev`'s tree) skips the
suites in one line. `RK_GATE_FULL=1` runs them anyway.

`tests/frozen/` holds a small ledger of rk 0.3.9 and the exact files that `rk migrate`
makes of it, which never change: when `test_parts.py` goes red over them after a new form
of the ledger, copy the code that the old step needs into the folder of that step.

Between releases, before you push `dev`: run the suites of the parts you changed
and `bash scripts/release_check.sh --rules`. It runs every check except the
release-only version bump rule and the suites, in well under a minute, and
writes no pass stamp. The push runs all suites on GitHub, on Windows, Linux and
macOS: see [tests on GitHub](testing-github.md). `--landing` in place of
`--rules` runs them here too.

A push to `main` or a tag runs the gate in the pre-push hook. A pass leaves a
pass stamp in `.git/rk-gate/` (shared by all worktrees, never committed). Its
name comes from the range's commits, `origin/main`, the annotated tags on those
commits, the denylist, the gate scripts and the paths and versions of the
system `bash` and `python3`. A later push of the same range reuses it: the hook
prints one line (which stamp, when written) instead of running the gate again.
The gate writes no stamp from a working tree with uncommitted changes or whose
tree is not the tip's, nor when it skipped a check. A hand run stamps the range
it checked, so a push reuses it only when it sends the same range (step 3
below). `RK_GATE_FULL=1 git push` forces the full run. The hook scans a
push for personal data once, also when the stamp is reused; for a new tag or a
first `main` a full gate run scans again.

## Making a release

A release is a merge commit from `dev` on `main` plus a tag `v<version>`, which
GitHub sets. `main` holds every commit of `dev`, so `git blame` leads to the
commit that wrote a line. The short list of releases is the tags:
`git tag -n1 --sort=-v:refname` (it shows each release commit's first line), on
GitHub the Tags page.

1. On `dev`: bump `src/research_kit/VERSION` and all three manifests together
   (`adapters/plugin/.claude-plugin/plugin.json`,
   `adapters/plugin/.codex-plugin/plugin.json`, `adapters/plugin/plugin.json`),
   commit, and run `bash scripts/release_check.sh`. Do not name that commit
   `research-kit <version>`: the name belongs to the merge.
2. With `main` checked out, after `git fetch`:
   `git merge --no-ff dev -m "research-kit <version>"`.
3. `bash scripts/release_check.sh` on `main`: the range `origin/main..HEAD`,
   what the push sends. If it fails: `git reset --keep origin/main`, fix on
   `dev`, start again.
4. Push `main` (GitHub Desktop will do). GitHub adds the tag `v<version>` within
   a minute or so; `git fetch` brings it here. When the release commit's
   name and `VERSION` differ, that run fails and sets no tag. Then raise the
   version and release again; the wrong commit stays without a tag.
5. With `dev` checked out: `git merge --ff-only main`, then push `dev`. Both
   branches now name the same commit: 0 ahead, 0 behind. Git refuses when
   something landed on `dev` since step 2: then `git merge main`.

Releases up to 0.3.8 are one squashed commit each on `main`.

To change a generic rule, edit the template, bump its stamp line and the
version, release, then run the `rk-sync` command in each repo.
