<!-- research-kit-kind paper: 2026-12-23a -->
# Kind: paper

Rules for writing a research paper: literature, writing stages, citations. They add to the core `AGENTS.md`; they never relax it. Stage folders are `pm/stages/NN-paper-<topic>/` (full mode); in light mode the stage table is a checklist only. Placeholder `<ID>` = paper id from the appendix.

## P0. Prerequisite: ARS skills (academic-research-skills)

Paper pipeline runs on ARS, an optional skill pack of the agent tool. First session in a paper repo: lead checks it is present (`rk guide setup` says how in the tool in use). Absent: where that guide has install steps, ask user to install (recommended) or proceed without ARS; where it has none, run each stage by hand and tell the user. Install and update are user-run (give the command in its own message). Never improvise the pipeline silently. Update announced: tell user; never update silently mid-stage. Why: a skill-pack change mid-stage changes what produced the deliverable.

ARS = default tool for every literature and writing stage. Use it, don't reinvent. Which step in which stage: table in P2 (only stage -> mode map). Mode names: ARS's `MODE_REGISTRY.md` (single source of truth); check names there when opening a stage.

- Invoke PARENT skill with mode arg on session model. Shortcut commands that pin a smaller model: `rk guide setup`.
- ARS runs inside the working mode (one-on-one or team, core 1), not beside it. Interactive modes (plan, Socratic dialogue) = user dialogue, run in lead session. Every mode writing a deliverable file (scan, outline, full, revision) is driven by the lead one-on-one, or by a named teammate when a team runs. Output still goes through the critic loop (`rk guide team`) when a team runs and, for literature, always the cross-audit (P5.6). ARS's own agents (`synthesis_agent`, `research_architect_agent`, `report_compiler_agent`) are dispatched by the skill itself; they don't replace the roster and aren't addressed via MESSAGE.
- ARS outputs land in the stage folder named in `BRIEF.md`, never in `paper/` or `pm/` root.
- Record in stage README which ARS skill + mode + version produced each deliverable. Why: reruns must be reproducible.

## P1. First session (after steps 1-4 of the first session, `rk guide setup`)

1. ARS check (P0).
2. Create `paper/library/pdfs/` and `paper/archive/`. `paper/manuscript/` waits until the draft stage.
3. Skeleton files, headings only (jr): `pm/living/paper_ledger.md` (first line `Repo tag: <tag>`, then header row from P5.1).
4. ASK user which reference-manager tag marks this repo's library entries (Zotero tag, e.g. `mypaper`). Short, lowercase, unique per paper repo, so every library entry traces to its repo. Propose one derived from `<ID>` as recommended option; user may type own. Never start any import or fetch before the tag is fixed. Record in appendix + first line of `pm/living/paper_ledger.md`.
5. Appendix lines for this kind: working title + venue + length; authors (first/main, co-authors, supervisor); reference manager + repo tag; paper topic (3 lines, for scoping literature work).
6. Existing material (thesis, draft, reference list)? -> open a seed stage (row 1, P3). Else -> open the goal + lit-scan stage (row 2). First ARS deliverable either way = `pm/living/GOALS.md`, agreed with user before any scan starts.

Roles for this kind: user = first/main author; co-authors and supervisors get neutral wording in text. `pm/living/paper_ledger.md` is the import teammate's file when a team runs: the lead never edits it then; one-on-one the lead is its one writer. Why: one writer per paper_ledger keeps it in sync with the library.

## P2. Stage table

Column `#` = order, not stage number (NN is the next free number, core 3.1). Adapt the stage set per paper; ARS skill + mode per stage kind stays. Lead names skill + mode in `BRIEF.md` when opening the stage. Stage with no ARS entry = no ARS, never invent one. Driver column and "teammates" in it = team roles when a team runs; one-on-one the lead drives every row (core 1).

| # | stage | ARS skill (mode) | consumes | driver | deliverable | Done when |
|---|-------|------------------|----------|--------|-------------|-----------|
| 1 | seed existing material (optional, P3) | none (import teammates, P5.1-P5.3, P5.8) | existing refs, PDFs, bib | jr/sr | paper_ledger, PDFs, tagged library entries, corpus passport | sync check passes (P5.1); passport validator exits 0; no BLOCKING open; minors logged as debt |
| 2 | goal + lit-scan | `deep-research` (`three-way-scan` / `lit-review` for scan; `socratic` optional for GOALS dialogue, skip if user has concrete goals) | passport if seeded | lead: GOALS dialogue, writes `pm/living/GOALS.md`, user confirms. exp/sr: scan | `pm/living/GOALS.md`, scan files ending in `## Candidates for paper_ledger.md` | user's GOALS sign-off logged as a user decision before the scan starts; cross-audit file (P5.6) exists with every conflict resolved |
| 3 | source sync | none (import teammates, P5.1-P5.3) | candidates | jr/sr | paper_ledger = PDFs = tagged library entries, passport rebuilt | sync check passes; passport fresh (P5.8) |
| 4 | scan update | `deep-research` (`three-way-scan` / `lit-review` / `fact-check`, full-text re-read) | paper_ledger, passport | exp read, sr audit | updated scans | cross-audit file exists, every conflict resolved |
| 5 | experiments / benchmarks (only if new runs needed) | none (core 6 + `rk guide bench`). `deep-research` `fact-check` only for literature claims | GOALS | sr/exp | `deliverables/bench/` | run sheet commands reproduce the outputs; no BLOCKING open; minors logged as debt |
| 6 | code / prep, reruns `NNb` (only if experiments need a rerun) | none (core 6 + `rk guide bench`) | experiments | sr/exp | code, run sheet, numbers | quality gate exits 0; numbers stamped at a clean commit; no BLOCKING open; minors logged as debt |
| 7 | plan | `academic-paper` (`plan`), session model | GOALS, scans, numbers | lead session (Socratic user dialogue) | `chapter_plan.md`, `insight_collection.md` | both files exist; no BLOCKING open; minors logged as debt; user decisions logged verbatim |
| 8 | outline | `academic-paper` (`outline-only`) | chapter_plan, insight_collection, passport | exp writer teammate | `outline.md`, `claims_register.md` | every claim in `claims_register.md` has an owner file; no BLOCKING open; minors logged as debt |
| 9 | full draft | `academic-paper` (`full`). `academic-pipeline` only phase-by-phase (Mode B: `ARS_PASSPORT_RESET=1` + `resume_from_passport`, one pipeline stage per paper stage), else it swallows rows 10-12 | outline, claims_register, passport | exp writer, sr support | `paper/manuscript/current/` | no BLOCKING open; minors logged as debt; `citation-check` run with no open error; README records which integrity gate ran (`academic-pipeline` mid-entry at Stage 2.5, stopped at its checkpoint), or none |
| 10 | review | `academic-paper-reviewer` (`full`; `methodology-focus` for method-heavy paper) | draft | exp | `paper/manuscript/reviews/`; keep Revision Roadmap + Round-1 reviewer config cards (needed by `re-review`) | panel report and Roadmap files exist; user has read the panel report (logged as an event) |
| 11 | revision | `academic-paper` (`revision`; `revision-coach` on real reviewer comments; `rebuttal-audit` on response letter), then `academic-paper-reviewer` (`re-review`) | Roadmap, pre-revision draft, response letter, Round-1 cards, author sidecar (else `re-review` returns `manifest_incomplete`) | exp | new `paper/manuscript/versions/vNN_*`, response letter | `re-review` marks every Roadmap item resolved or rebutted; no BLOCKING open; minors logged as debt |
| 12 | finalize | `academic-paper` (`abstract-only` with language pair from outline Phase 0; `citation-check`, `disclosure`, `format-convert`) | final draft | sr | final manuscript, disclosure | final `citation-check` with no open error; README records which gate ran (Stage 4.5 exists only inside `academic-pipeline`), or none |

`sr-screener` (ARS >= 3.23.0): only for systematic / scoping / rapid reviews, only on user request, as own stage `NNb` after a `deep-research` `systematic-review` (or `sr-screener` `protocol`) stage. Input = database exports (RIS / nbib / WoS / CSV) + protocol. Modes protocol -> pilot -> ta-screen -> ft-screen -> report. Its `literature_corpus` output becomes the passport (P5.8). `systematic-review` never hands over to it automatically.

Freeze step at close (step 5 of the stage close checklist, `rk guide close`): from the draft stage on, freeze `paper/manuscript/versions/vNN_<label>/` (lead). Why: reviews and response letters cite a fixed text.

## P3. Existing material to adopt

Thesis, draft or reference list: row 1, no ARS. paper_ledger metadata comes from retrieved records (Crossref/DataCite), never copied from the adopted bib (it may carry errors). Each adopted PDF gets an identity check (title + first author + year) and a provenance note. An existing draft goes to `paper/archive/` as input for GOALS dialogue and outline, never into ARS mid-entry. paper_ledger -> ARS corpus passport (P5.8), otherwise ARS ignores the seed. First ARS stage = row 2, after the passport exists.

## P4. Paper folders, brief appends, claims

```
paper/
  library/pdfs/     all PDFs, never sorted by stage
  archive/          pre-project / superseded material, historical only
  manuscript/       created at the first full-draft stage
    current/        main text + refs file - always the latest
    figures/        final figures; each lists the module that produced it
    versions/       frozen vNN_<label>/ at every stage close from the draft stage on
    reviews/        simulated + real reviews, response letters
```

Brief appends (`rk guide team`, brief template) for this kind:
- Research briefs state PDF reading mode (P5.4) and page-cite rule (P5.5).
- Touching the reference manager: paste its rules (P5.2) into the brief.
- Fetcher brief: step 1 = reference-manager check (P5.3).
- Scan / audit briefs: every candidate gets the manager lookup (P5.1).

Claims (in addition to core 5.1-5.2):
- Claims affirmative: say what we do. No "nobody / first / unlike X", no attack on a named group. Method contrasts at the level of method families. Why: such claims rarely survive review.
- Prior art: credit lineage explicitly (who computed it first, even if only for a different device). Contribution = scale + uses unless a read proves otherwise. Every novelty sentence survives the claim-survival table (claim -> closest prior art -> "survives as ...").
- Co-author works cited neutrally.
- `claims_register.md` (outline deliverable): one row per claim with owner file + wording guardrails. Critics check every draft against it.

## P5. Literature and sources

### P5.1 paper_ledger

`pm/living/paper_ledger.md` = single list of every source. One row per source:
`| key | authors (year) | title | venue | DOI | role | pdf | reference-manager key/tag | status |`
- role in `core | method | standard | software | related-work | optional`.
- status in `ok` (row + PDF + manager) / `no-pdf` / `manager-only-metadata` / `failed:<reason>`.
- DOIs verified via Crossref (DataCite for theses/datasets) before entering paper_ledger. Else `DOI unverified`.
- PDF naming: `Author et al. - YEAR - Title.pdf`, in `paper/library/pdfs/`.
- First line of paper_ledger = `Repo tag: <tag>` (P1 step 4). Every source filed in the reference manager and tagged with it. Tag = only link library entry <-> repo. Teammate adding an item sets the tag in the same call; item without tag = sync-check failure. Item already in library (other repo's tag): ADD this repo's tag (items carry several repo tags). Never remove or rename another repo's tag, never create a duplicate item.
- paper_ledger row, PDF, reference-manager entry stay in sync. Each import pass appends `## Sync check (<date>)` (PDFs <-> `ok` rows 1:1; manager tag set = paper_ledger set; counts asserted by per-key checks, never from a capped search result). The checker is a script frozen in the stage's `code/`; it checks per key via the manager's local API across all libraries, accepts a PDF or EPUB child, and exempts group items from the file-child test. With the user's logged decision to work without attachments (`rk guide zotero`), no item needs a file child; the check then says so in its output, with the decision's id.
- Single writer on paper_ledger at any time (import teammate; one-on-one the lead). Scans and audits end with `## Candidates for paper_ledger.md` in row format; every candidate row (any work named that is not yet in paper_ledger) carries the result of a manager lookup by DOI, then title, across all libraries, in the `reference-manager key/tag` cell: `<manager key>, PDF yes/no` or `not in manager`. The scanner only reports it. Never a new item for a work already in the manager: with a PDF/EPUB child no fetch (copy from manager storage); without a file, retrieval ladder from step 2 and attach to the existing item. Tagging and paper_ledger rows stay with the import teammate, who merges the candidates.
- Open-access substitutes: separate paper_ledger row + separate manager item, cross-referenced. Cite original, read and quote substitute.

### P5.2 Reference manager (Zotero)

Zotero writes follow `rk guide zotero`: read it before any write; it names how a teammate that touches Zotero is spawned. Guide absent (rk older than 0.3.2): ask the user to update rk; until then, no attachments. Why: the guide carries the preflight and stop conditions.
Rules to paste into every brief that touches the manager (the guide has the procedure):
- Attach files only through the desktop client's own storage sync (WebDAV), never vendor cloud (quota). Write mode hybrid/web: do NOT attach; the tool may silently upload to cloud while its reply claims WebDAV.
- New batch: attach ONE file first, verify it is not on the cloud (the guide's `/file` check). Any error mentioning quota or cloud storage: stop, report exact text.
- Never add an item from a file path: that attaches the file, whatever `attach_mode` says.
- With the user's logged decision to work without attachments nothing is attached anywhere in P5: the PDF stays in `paper/library/pdfs/`, and a fetch is closed when it lies there.
- Group libraries: no attachments on group items (their files always sync through the vendor cloud). Tag only, file stays in `paper/library/pdfs/`, paper_ledger manager cell `KEY (group <id>) / <tag>`.
- Writes (add, update, attach, collection edit) allow-listed in settings; anything else needs a user ask.
- Tag search caps at 100 results: verify sync by per-key metadata or the local HTTP API.
- Titles go in as plain text (strip `<i>`, `<scp>`, `&amp;`). Soft file-size limit ~28 MB: shrink with ghostscript, attach the small copy, keep the original.
- Other reference manager: record it in the appendix and adapt these rules there.

### P5.3 Retrieval ladder (every fetch brief)

A teammate may search and download by itself with a script in a temp folder, started as one plain line (`python3 <temp folder>/search.py`, may pipe into grep, head, tail, wc); the script writes its results and files into the temp folder itself (no `>` on the line, no `cd ... &&` before it). Not through `rk run`: no network there. The tool's own permission check may still ask. The lead reads such a script once before its first run, and keeps keys, daily quotas, `curl` lines, the browser, scripts in the project folder and moving files into the project (`paper/library/pdfs/`); a teammate hands those and the copy lines to the lead (core 1).
1. Reference manager first (lookup by the row's manager key when it has one, else by DOI then title across all libraries; children check; if a PDF child exists, copy it from manager storage, never fetch). Reads never gated, writes are.
2. Unpaywall / publisher OA link: a teammate by temp-folder script, the lead also via curl.
3. Browser automation (downloads land in `~/Downloads`; move into `paper/library/pdfs/`).
4. On failure: `rk add fetch "<key>: <title>" --note "DOI ...; URL ...; file <target filename>; manager <key>" --desc "<what is missing, for a human>" --link <task id> --who <name>`. Open fetch entries are what the user still fetches by hand (STATUS.md "Open fetches"). When the PDF arrives, the import teammate attaches it, flips the paper_ledger status, and runs `rk close F-<n> --note "attached" --desc "<which paper was attached, for a human>"`. No pointer row anywhere else.
A fetch the user cannot obtain and accepts as unread: `rk drop F-<n> --note "<what was tried>" --desc "<why it is given up, for a human>" --link D-<m>` (D-<m> = the user's decision; AGENTS.md 5.4). Why: given up = dropped plus the user's decision; shelved (`rk shelve`, known, not planned now) is not given up, and either tells a later session it was not forgotten.
A file the user supplied (their own download, a forwarded PDF): before briefing its import, check page 1 and the last page for a site stamp (`pdftotext -f 1 -l 1`, then the last page) and ask the user once if one shows. No import until they answered. Why: the user may not know a first search hit was a circumvention site, and an import done before the answer made the later decision false.
Fetcher reporting `FAILED` for a PDF already in the manager = brief error.

### P5.4 PDF reading mode (every read / audit / scan brief states it)

Extract text first (manager full text or `pdftotext -layout`). Read and quote from text. Open page images only for passages text cannot carry (equations, tables, figures, scans, non-Latin script) or to confirm a printed page, limited to pages in question. Never read a whole PDF as images (one stage produced 519 MB of transcripts with no gain in precision).

### P5.5 Page citations and re-reads

Give BOTH PDF page index and printed page (`PDF p. 7 / printed p. 569`). State cover sheet / online-first pagination. Quote <= 3 lines per claim. Read the passage yourself, never inherit a prior agent's page cite. Rows a prior pass marked "verified unchanged" get the same full re-read as changed rows. Why: inherited cites were wrong often enough to matter.

### P5.6 Literature scan pipeline

Scan -> cross-audit by a teammate (one-on-one: a one-off subagent) on a DIFFERENT model (expert read -> senior audit; senior scan -> full expert sweep, then senior audit). Audit written to a side file. Audit wins on conflict -> user check -> import teammate (paper_ledger + manager) -> sync check. No expert edits a deliverable without that cross-audit. Why: one model's blind spots repeat across its own passes.

### P5.7 Corpus saturation

Declare literature saturated explicitly (a user decision entry) after the last scan stops producing narrowing prior art. Log follow-up refs as "not fetched". Saturated corpus = skip outline Phase 1.

### P5.8 ARS corpus passport

ARS reads our sources only as `literature_corpus[]` in a Material Passport (`passport.yaml`); no adapter reads `paper_ledger.md`. Without a passport ARS searches external databases only and ignores paper_ledger. Needed in EVERY ARS literature / writing run after a source sync, not only adopted repos: `deep-research` (`lit-review`, `three-way-scan`, `full`, `systematic-review`), `academic-paper` (`outline-only`, `full`). `socratic` and `plan` never read it.
- Build with a converter script in the stage's `code/`: paper_ledger -> passport, `obtained_via: other`, one entry per paper_ledger row, unfillable rows to `rejection_log.yaml`. Write `HANDOFF_ars_corpus.md` for it (goal, inputs, converter, validator, how the run locates the passport).
- Validate with ARS's `scripts/check_literature_corpus_schema.py --passport <file>`.
- Adapter dependencies (`requirements-dev.txt`): user installs, agents never do.
- Rebuild after every paper_ledger change (any edit, not only a source sync); fresh iff passport `obtained_at` == paper_ledger mtime. The converter asserts the expected row count (bump it with each paper_ledger change) and has a selfcheck; full author lists live in a side file the converter reads (the paper_ledger row keeps "X et al."). First ARS run on a new passport: check the "PRE-SCREENED FROM USER CORPUS:" block sums to the entry count (a wrong path fails silently).
- GOALS / research question first: corpus entries are screened against it like any search hit.
- How a skill invocation locates `passport.yaml` is not documented: record the answer in the `BRIEF.md` of the first stage that uses it.

## P6. Writing stages (plan -> outline -> draft -> review -> revise)

- Plan stage: Socratic chapter-by-chapter (lead session, user dialogue), argument stress test on goals + numbers. Output `chapter_plan.md`, `insight_collection.md`. Each user decision is a decision entry, the user's words in its `--because` (core 5.3).
- Outline stage: structure, word budget per section, figure/table plan, evidence map (every claim -> source key), transitions, open items carried to draft; `claims_register.md`. Phase 0 confirms genre, venue, citation style, abstract language, length.
- With a team, every written deliverable runs the critic loop (`rk guide team`) before the user sees it: writer teammate (expert) -> loop critic `crit1` + the round's disposable critic -> fix -> v2 -> v3 at most (two fix rounds), then escalate. One-on-one: the lead writes and reviews it against `claims_register.md`; a critic only on the user's ask (core 1). Keep every version. Why: the user's reading time is the scarcest review.
