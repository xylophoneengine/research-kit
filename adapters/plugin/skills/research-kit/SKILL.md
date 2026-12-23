---
name: research-kit
description: Use when starting a research repo (paper, software, reverse-engineering, experiment, thesis), when adding a kind to one, when upgrading it from light to full mode, when a repo's AGENTS.md or kind files may be outdated against the research-kit templates, when the user says "close stage", or when the user asks to set up, upgrade, sync or close out a research-kit repo or to open its ledger viewer.
---

Run `rk guide <topic>` and follow it, by mode: init, add-kind and upgrade `rk guide setup`; sync `rk guide sync`; a ledger from rk 0.2.x `rk guide migrate`; close `rk guide close`; import `rk guide import`; the viewer `rk guide viewer`; the ledger commands `rk guide ledger`.

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session.
