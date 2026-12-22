---
name: rk
description: research-kit menu - set up, add a kind, upgrade, sync, close a stage or compaction
argument-hint: "[action]"
---

Run `rk guide menu` and follow it. Words the user gave after this skill's name: the action, for example `sync` or `close`; none: show the menu.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
