# Tests on GitHub

[Back to the README](../README.md)

A push of `dev` runs the test suites on GitHub's machines: the workflow "Tests"
(`.github/workflows/tests.yml`). Six jobs run them: Windows, Linux and macOS, each with
Python 3.9 and with the newest Python. Each of them runs every suite the release gate runs;
only the test of the gate itself does not run on Windows. A seventh job, "viewer page",
runs the tests of the page once, on Linux: a page is the same on every system. The
release gate stays the last check before a release: it checks more than the suites.

`rk run` has no sandbox on Windows yet, so it refuses there: one line, exit 126, and
nothing is started. Its suite checks that refusal on Windows and skips the tests that
need macOS or Linux.

## Pass on what failed

1. Open the repository's Actions tab, then the newest "Tests" run.
2. Its summary page shows one text block per job. Copy the block of each job that is
   red, with the button in its corner.
3. Send them to whoever repairs the suites, or paste them to your agent.

## Read the list

| Line | Meaning |
|---|---|
| the first two | the system (on Windows with version and build) and the Python it ran on |
| `MXC: yes` or `MXC: no` | only on Windows: whether this Windows has the functions of MXC, Microsoft's sandbox, which `rk run` is to use later. For information: it never makes a run fail |
| `temp folders: ...` | only on Windows: the temp folders that Windows names, where `rk browser` saves files, and the one Python uses. For information too |
| `2 of 31 suites failed` | the result; the run is red when a suite failed |
| `ok      <suite> (5 s, 30 skipped)` | passed; `skipped` counts the tests that do not run on this system |
| `FAILED  <suite> (exit 1, 9 s)` | below it the names of the failed tests, then the end of each error |
| `FAILED  <suite> (stopped at 1800 s)` | the suite hung; below it the last lines it printed |

The full output of every suite is in the job's log.

GitHub shows the button that starts the workflow by hand only once the file is on
`main`. Until then, "Re-run all jobs" on an old run repeats that run's commit.
