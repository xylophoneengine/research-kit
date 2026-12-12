---
description: Set up a research repo (AGENTS.md, pm/ folder, kind files)
argument-hint: "[repo_dir]"
---

Invoke the `research-kit:research-kit` skill, mode init. Arguments: $ARGUMENTS

The skill asks its questions in two calls (at most four per call): the first four are kinds, mode, git policy and "Keep pm/ and the rule files out of git (local only)?", which sets `--pm local` (default no, `--pm tracked`); the global note and "Download a search model for meaning-based search? (~25 MB, CPU, local)" (default no; yes runs `rk semantic on` after init; on a machine that cannot run it the skill prints the reason instead of asking; when rk lacks the semantic extra the question says a reinstall with the extra comes first, and `rk semantic on` is run again after it) come in a second call. `--pm local|tracked` may also be given directly. `--pm local` writes `pm/config.json`; `rk doctor` then starts with `pm: local only (pm/config.json): git checks on pm/ skipped`.

**First session in a new repo** (moved here from core AGENTS.md 0.2; run it after the skill, in this session or the first one after it):

1. `rk init` created the `pm/` tree, the appendix fields, the kinds block and the `.gitignore` block (local only: the exclude block instead). Verify they exist; never hand-build a second tree.
2. Root `CLAUDE.md` = a two-line pointer: "read AGENTS.md and pm/README.md; AGENTS.md is the agent file, not CLAUDE.md" (init keeps its Compact Instructions block). Add `**/.cache/` and credential files to `.gitignore` before the first fetch or import. Why: API keys land in caches and transcripts.
3. Skeleton file, headings only (lead): `pm/living/GOALS.md`.
4. Fill the rest of the appendix with the user via AskUserQuestion; open questions (title) stay plain text. No silent defaults: an unanswered item -> `rk add deferred "<item>" --owner user --desc "<for a human>"` (title: one line, 160 characters at most). Why: a guessed default becomes an unrecorded decision.
5. Run the first-session steps of each active kind file (the skill's init step 3).
6. `pm/living/GOALS.md` (goal, scope, claims or targets; open questions are deferred entries, `--owner user`) is agreed with the user before any scan, build or run starts; the kind's stage table says which stage writes it (paper: after an optional seed). Why: work is screened against the goals.
