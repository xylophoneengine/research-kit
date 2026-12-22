---
name: rk-close
description: Only when the user asks - close the current stage with the close checklist
argument-hint: "[stage]"
disable-model-invocation: true
---

Run `rk guide close` and follow its checklist, the single source: never work from memory or a copy. Words the user gave after this skill's name: the stage; none: the stage this session claims.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
