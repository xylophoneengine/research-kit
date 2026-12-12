---
description: Set up a research repo (AGENTS.md, pm/ folder, kind files)
argument-hint: "[repo_dir]"
---

Invoke the `research-kit:research-kit` skill, mode init. Arguments: $ARGUMENTS

The skill asks its questions in two calls (at most four per call): the first four are kinds, mode, git policy and "Keep pm/ and the rule files out of git (local only)?", which sets `--pm local` (default no, `--pm tracked`); the global note and "Download a search model for meaning-based search? (~25 MB, CPU, local)" (default no; yes runs `rk semantic on` after init; on a machine that cannot run it the skill prints the reason instead of asking; when rk lacks the semantic extra the question says a reinstall with the extra comes first, and `rk semantic on` is run again after it) come in a second call. `--pm local|tracked` may also be given directly. `--pm local` writes `pm/config.json`; `rk doctor` then starts with `pm: local only (pm/config.json): git checks on pm/ skipped`.

**First session in a new repo** (moved from core AGENTS.md 0.2): its steps are in `rk guide setup`, section "First session in a new repo"; run them after init, in this session or the first one after it.
