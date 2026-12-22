---
name: rk-sync
description: Sync AGENTS.md and kind files with the research-kit templates
argument-hint: "[--write] [--git user|orchestrator|integrator] [--pm local|tracked]"
---

Run `rk guide sync` and follow it. Words the user gave after this skill's name: options for `rk sync` (`--write`, `--git user|orchestrator|integrator`, `--pm local|tracked`); none: start with the dry run.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
