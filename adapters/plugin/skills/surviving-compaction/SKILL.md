---
name: surviving-compaction
description: Use when the user says "get ready for compact", "prepare for compaction", "I'm stopping here" or similar in a long session; when context is nearly full during multi-step or multi-agent work; when a session starts from a context summary ("This session is being continued from a previous conversation"); or when the user asks "where did we leave off?" after a break. Also use when spawning subagents or recording user decisions in a session long enough to be compacted.
---

Run `rk guide compaction` and follow it (prepare or resume).

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
