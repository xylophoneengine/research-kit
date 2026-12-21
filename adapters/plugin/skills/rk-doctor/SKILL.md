---
name: rk-doctor
description: Check the ledger and its refs (rk doctor); read-only
argument-hint: "[--stage S-n] [--limit N]"
---

Run the ledger check and change nothing: `rk doctor`. Words the user gave after this skill's name: append only `--stage S-<n>` and `--limit <number>` from them; none: run it as it stands.

Show the user the last line (`doctor: N hard, M soft`), every HARD finding, and the SOFT groups with their counts. A group that ends in `+N more` is cut at 20 lines: rerun with `--limit 0` when a HARD group is cut. Propose a fix per group; apply none before the user says so. No ledger in this repo: say so and stop.

`rk` not on PATH: use the line the session start block prints for it. rk missing: ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
