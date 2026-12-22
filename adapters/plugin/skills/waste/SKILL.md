---
name: waste
description: Lead (main session) only. Use instead of rm/rmdir/git rm whenever a file or folder inside a repo should be deleted, cleaned up, replaced, or discarded (stale outputs, superseded PDFs, failed runs, scratch files in the repo). Moves it to <repo>/pm/waste/ (<repo>/WASTE/ when the repo has no pm/) with a ledger row; the user empties it by hand.
---

Run `rk guide waste` and follow it (it prints the installed path of waste.sh).

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session; until then nothing is deleted or moved.
