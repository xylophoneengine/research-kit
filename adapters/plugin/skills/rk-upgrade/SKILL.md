---
name: rk-upgrade
description: Only when the user asks - upgrade a repo from light to full mode
argument-hint: "[repo_dir]"
disable-model-invocation: true
---

Run `rk guide setup` and follow its upgrade part. Words the user gave after this skill's name: the repo folder; none: the current one.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
