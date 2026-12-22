---
name: s-comp
description: Handoff before or after a compact, prepare or resume (short for surviving-compaction)
argument-hint: "[prepare|resume]"
---

Run `rk guide compaction` and follow the part the user named after this skill's name, `prepare` or `resume`. None named: a session that just started from a context summary, or the user returning after a break, means resume; otherwise prepare.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
