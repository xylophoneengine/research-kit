---
name: rk-add-kind
description: Add a kind (paper, software, reverse-eng, experiment, thesis) to a repo
argument-hint: "[kind]"
---

Run `rk guide setup` and follow its add-kind part. Words the user gave after this skill's name: the kind; none: ask which of the kinds not yet active.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
