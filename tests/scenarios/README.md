# Scenario suite

Plays whole sessions end to end, the way an agent runs them: `rk` commands and hook calls
(with their stdin JSON and environment) in a temp repo, real processes, and checks what
the agent would see (output text, size, exit code, run time) and what the ledger holds
afterwards. It complements the unit suites: they check one command on a prepared state,
this checks sequences, several sessions on one ledger, and hooks together with `rk`.

Stdlib only. Python 3.9+ (macOS system Python included), macOS / Linux / Windows.
No network, no install. Everything happens in a temp dir the runner makes; it never
touches the checkout it lives in or any real ledger.

## Run

```
python3 -I tests/scenarios/test_scenarios.py [options]
```

Works from any working directory. It first runs the runner's own self-test (`PASS
test_...`), then every scenario (`PASS scenario S-01 ...`), prints a summary line and
`all ok` (exit 0), or the failures (exit 1). The release gate finds it by its name
(`test_*.py` under `tests/`) and runs it with both Pythons. The folder is a test tool:
pyproject.toml ships none of it.

| Option | Meaning |
|--------|---------|
| `--only S-01,I-3` | run these scenarios only (repeatable); skips the self-test |
| `--list` | list ids, tags and titles |
| `--keep` | keep every temp repo (one that fails unexpectedly is always kept and named) |
| `--timing` | print the median wall time of the prompt-hook steps (design R13, target 150 ms) and, per `target` scenario, `WOULD PASS NOW` or `still fails` |
| `--plugin-root DIR` | plugin under test (the folder with `hooks/` and `skills/`, its core two levels up in `src/research_kit/scripts/`); default: `adapters/plugin` of the clone this file lives in; also env `RK_SCENARIO_PLUGIN_ROOT` |
| `--via sh` | hooks through the launcher `hooks/rk-hook.sh <event>` (running this core's rk) instead of `rk.py hook <event>` directly |
| `--strict-xpass` | a `target` scenario that passes counts as a failure |
| `--scenarios-dir DIR` | load `<letter><nn>_*.py` scenario files from DIR (repeatable) instead of the built-in ones; skips the self-test. Files may import a sibling module of their folder. Use it for scenarios that must not live in this tree |
| `--builtin` | with `--scenarios-dir`: also load the built-in scenarios |
| `--trace [N]` | print every step's command, time and the first N lines (default 14) of its stdout |
| `--discard` | remove the temp repos of failing scenarios too |

## Result words

- `PASS` / `FAIL`: a `current` scenario.
- `XFAIL`: a `target` scenario that fails today. Expected, not a failure. It is the
  executable form of a wanted behaviour.
- `XPASS`: a `target` scenario that passes: the feature landed. Change its tag to
  `current`. Not a failure unless `--strict-xpass`.
- `SKIP`: a tool listed in `needs` (or `git` / `bash` when used) is missing.

A failure prints the scenario, the step number and failing check, the command, the
environment it added, exit code, time, the first 20 lines of stdout, the last 10 of
stderr, and the ledger line count; the temp repo is kept and its path printed.

## Scenario files

`scenarios/s<nn>_<name>.py` and `scenarios/incidents/i<nn>_<name>.py`, each defining
`SCENARIO` (a dict) or `SCENARIOS` (a list). Data only. Unknown keys anywhere are an
error (a typo must not pass silently).

```python
SCENARIO = {
    "id": "S-03",                      # unique
    "title": "one line",
    "tags": ["current"],               # "current" must pass; "target" = wanted, not built
                                       # (other tags, e.g. "incident", are free)
    "source": "where the behaviour is defined",
    "needs": [],                       # tool names; missing one = SKIP
    "budget_s": 20.0,                  # optional wall budget of the whole scenario
    "setup": {"preset": "stage-open"}, # see below
    "steps": [ ... ],
}
```

The ledger of a scenario is in weekly files (a `ledger_file` copy stays in one file): a step
that names `pm/ledger.jsonl` in `edit` or in `has:`/`lacks:` means the newest week's file.

`setup`: `preset` is `"empty"` (no entry), `"stage-open"` (empty plus one
open stage made through `rk add stage ... --open`, unclaimed; the runner logs the decision it
comes from as E-1, here and before any such step without `--why`), `{"fixture": "name.jsonl"}`
(copied from `fixtures/` next to the scenario file, else from `scenarios/fixtures/`), or
`{"big": 5000}` (generated), or `{"ledger_file": PATH, "cut_at": "2026-01-01T10:00:00+01:00"}`
(a copy of the ledger at PATH, absolute or relative to the scenario file, keeping only the
events with `ts` <= `cut_at`, compared as instants; without `cut_at` the whole file; the
source is only read). `"git": True` runs `git init` and one commit;
`"worktree": "wt"` also adds a linked worktree `wt` next to the repo (the worktree has
no `pm/`). The repo is `<temp>/repo`.

`variants`: a list of dicts that override top-level keys; each becomes its own scenario
(use it for one trigger against two fixtures).

### Sessions

`"as": "A"` runs a step as session A: a fixed valid UUID per name. For `rk` it is set as
`CLAUDE_CODE_SESSION_ID` and `--who A` is added; for a hook it becomes `session_id` in
the stdin JSON. Without `as` there is no session id at all (the runner removes the
variable). In strings, `{sid_A}` is A's id and `{sid8_A}` its first 8 characters.
Other variables: `{repo}`, `{wt}`, `{T}` (the temp dir), `{n}` (run number of a
`repeat` step), and any value saved by `"save": {"name": "regex with one group"}`.

### Steps

```python
{"do": "rk", "as": "A", "argv": ["add", "task", "t", "--note", "n", "--desc", "d"],
 "cwd": "repo",            # "repo" (default), the worktree name, or a path in the temp dir
 "repo_flag": True,        # False: do not add --repo (test discovery from a worktree)
 "expect": {...}}

{"do": "hook", "name": "handoff-start", "as": "B",
 "stdin": {"hook_event_name": "SessionStart", "source": "startup"},   # dict or raw text
 "env": {"RK_RECALL": "off"}, "via": "py", "global": True, "expect": {...}}

{"do": "edit", "path": "pm/ledger.jsonl", "append": "{not json\n"}    # or write / replace: [old, new]

{"do": "par", "steps": [ ...rk / hook steps run at the same moment... ],
 "expect": {"all_exit": 0, "ledger": {...}}}

{"do": "check", "expect": {"ledger": {...}, "files": {...}}}          # state only
```

Hook names: `handoff-start`, `handoff-pre`, `handoff-post`, `prompt`, `guard-delete`,
`ledger-guard`. Hooks get `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PROJECT_DIR` (= the step's cwd).
Every step gets `RK_INDEX_DIR` inside the temp dir, so nothing is written to a home cache.
A tool-call hook is a `ledger-guard` step with the tool's stdin, for example
`{"tool_name": "AskUserQuestion", "tool_input": {...}}`; switches such as
`RK_RECALL=off` go in the step's `env`.
Other step keys: `repeat: N` (run N times in a row; prompt steps feed `--timing`),
`timeout_s` (default 30; a step that hangs is killed and fails as "hung").

### Expectations

All keys optional; every given key must hold; every failure is listed.

| Key | Meaning |
|-----|---------|
| `exit` | exit code, default 0 |
| `out_has`, `out_lacks` | substrings in stdout |
| `out_re` | regexes, multiline (`^` matches at each line start) |
| `out_empty` | stdout is empty |
| `out_max_chars`, `out_bytes_max`, `out_max_lines` / `out_lines_max` | size of what the agent gets |
| `max_s`, `ms_max` | wall time of the step (seconds / milliseconds); like `budget_s` not checked where `RK_NO_TIME_LIMITS` is set, as on GitHub |
| `err_empty`, `err_has` | stderr |
| `decision`, `reason_has`, `context_has` | guard hooks: `deny` / `ask` / `none`, text of the reason, `additionalContext` |
| `same_as: N` | stdout equals that of step N |
| `ledger` | see next row |
| `files` | `{"glob relative to the repo": "exists" | "absent" | "has:TEXT" | "lacks:TEXT"}` |
| `all_exit` | (par) every inner step exits with this code |

`ledger` keys: `lines`, `parses` (every line is JSON), `ids` (these ids have an `add`
event), `unique_ids`, `events` (`{"add": 3}` exact counts), `status` (`{"D-1":
"superseded"}`, read through `rk list --all`), `sid_on` (`{"D-1": "A"}`: the add event
carries A's session id), `no_event` (`{"ev": "add", "type": "decision", "sid": "A"}`:
no event matches), `unchanged` (the bytes equal those before the step).

### Global checks on every hook step

On top of the step's own `expect`, unless the step sets `"global": False`: exit code 0;
no `Traceback` in stdout or stderr; stdout at most 9,500 characters (design R10; the host
cap is 10,000); no home-directory path in stdout (R24; the plugin's own path is cut out
first because the `rk()` line prints it, and the check is off on a machine whose temp
dir lies under the home directory).

### Hook text markers

Lines the v0.3 hooks print, for `out_has` / `out_re` when the features land:
`[rk focus]`, `[rk brief]`, `[rk anchor]`, `[rk recall]`, and pointer lines starting
`- <ID> ` (for example `{"out_re": [r"^- D-1 "]}`).

## Adding a scenario

1. Copy the closest `s*.py`, change id, title, steps. Invented content only: the repo is
   public (no real titles, paths, names, addresses).
2. Run `--only <id>`; make it pass (`current`) or fail on purpose (`target`).
3. A `target` scenario is the requirement; when the feature lands the suite reports
   `XPASS`: change the tag.

## Budget

About 5 s on Python 3.15, about 30 s on the macOS system Python 3.9 (an `rk` process is
about 3x slower there). Per-step time limits are 5 to 20 times the measured values: they
catch a 10x regression, not 20 %.
