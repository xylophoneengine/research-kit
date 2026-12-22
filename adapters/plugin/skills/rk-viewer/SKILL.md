---
name: rk-viewer
description: Only when the user asks - start or stop the ledger viewer (rk ui) in the browser
argument-hint: "[start|stop|status] [--port N] [--repo DIR]"
disable-model-invocation: true
---

Run `rk guide viewer` and follow it. Words the user gave after this skill's name: `start`, `stop` or `status`, and for a start `--port N` and `--repo DIR`; none: start it.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
