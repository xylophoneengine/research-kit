---
name: zotero
description: Use before any Zotero MCP write (zotero_add_item, zotero_attach_file, tags, collections, zotero_update_item, zotero_batch_update) and whenever the Zotero MCP misbehaves in a new repo. Holds the tested procedure, the preflight script, recipes and the stop conditions that keep PDFs off zotero.org storage.
---

Run `rk guide zotero` and follow it (it prints the installed path of preflight.py).

rk missing or older than this plugin (no `rk guide`, or it does not know this topic): ask the user to run "uv tool install git+https://github.com/xylophoneengine/research-kit" (an older rk: "uv tool upgrade research-kit"), then start a new session; until then, no Zotero writes.
