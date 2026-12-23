# Papers and Zotero

[Back to the README](../README.md)

## The paper and thesis kinds

The `paper` kind runs its literature and writing stages on the
[academic-research-skills](https://github.com/Imbad0202/academic-research-skills)
plugin (ARS); the `thesis` kind reuses the same pipeline. In Claude Code install it
with `/plugin marketplace add Imbad0202/academic-research-skills`, then install the
plugin; the first session in a paper repo checks that it is there. In Codex, opencode
and Mistral Vibe the agent runs the same stages by hand from the kind file.

| Stage | ARS skill (mode) |
|---|---|
| goal and literature scan | `deep-research` (`three-way-scan`, `lit-review`, optional `socratic`) |
| plan | `academic-paper` (`plan`), in a dialogue with you |
| outline, full draft | `academic-paper` (`outline-only`, then `full`) |
| review | `academic-paper-reviewer` (`full` or `methodology-focus`) |
| revision | `academic-paper` (`revision`), then reviewer `re-review` |
| finalize | `academic-paper` (`abstract-only`, `citation-check`, `disclosure`, `format-convert`) |
| systematic reviews | `sr-screener`, on request |

Dialogue modes run in your session; so do modes that write a deliverable, unless you
called a team: then a named teammate runs them and critics review the result. ARS
reads your sources from a source list (its "Material Passport", `passport.yaml`)
built from `pm/living/paper_ledger.md`, the paper's own list of sources; without it ARS searches external databases instead.

A teammate may search and download by itself with a script in a temp folder, started
as one plain line (not through `rk run`, which has no network); the lead reads it once
before its first run and keeps keys, daily quotas, `curl` lines, the browser and
moving PDFs into `paper/library/pdfs/` ([safety.md](safety.md)).

## Zotero

Part of the research-kit plugin since 0.3.2 (before: the `research-kit-lit`
add-on): a skill that drives [Zotero](https://www.zotero.org) through the
[Zotero MCP server](https://github.com/54yyyu/zotero-mcp). Its one hard rule:
**PDFs and other files never go to zotero.org storage** (the quota is small);
they sync through your own WebDAV server.

Setup, once per machine:

1. Zotero desktop, version 10 or later (7 to 9 can only be read): Settings > Sync >
   File Syncing = WebDAV (your server), and Settings > Advanced > allow other
   applications to communicate with Zotero. Zotero must be running whenever the agent
   uses it.
2. Install the server in its own environment, for example
   `python3 -m venv ~/venvs/zotero && ~/venvs/zotero/bin/pip install zotero-mcp-server`.
3. Register it in your tool, in local mode, with the SQLite search and an **empty**
   API key. Keep the empty key and never put a real one there: without that line the
   server takes a key it finds elsewhere, and then it can write to zotero.org.
   `<home>` is the full path of your home folder.

   Claude Code, in a shell:

   ```
   claude mcp add zotero -s user \
     -e ZOTERO_LOCAL=true -e ZOTERO_SEARCH_BACKEND=sqlite -e ZOTERO_API_KEY= \
     -- ~/venvs/zotero/bin/zotero-mcp
   ```

   Codex, in `~/.codex/config.toml`:

   ```toml
   [mcp_servers.zotero]
   command = "<home>/venvs/zotero/bin/zotero-mcp"

   [mcp_servers.zotero.env]
   ZOTERO_LOCAL = "true"
   ZOTERO_SEARCH_BACKEND = "sqlite"
   ZOTERO_API_KEY = ""
   ```

   opencode, in `~/.config/opencode/opencode.json` (merge it into an existing `mcp`
   entry), then `opencode service restart`:

   ```json
   "mcp": {
     "servers": {
       "zotero": {
         "type": "local",
         "command": ["<home>/venvs/zotero/bin/zotero-mcp"],
         "environment": {
           "ZOTERO_LOCAL": "true",
           "ZOTERO_SEARCH_BACKEND": "sqlite",
           "ZOTERO_API_KEY": ""
         }
       }
     }
   }
   ```

   Mistral Vibe, in `~/.vibe/config.toml`:

   ```toml
   [[mcp_servers]]
   name = "zotero"
   transport = "stdio"
   command = "<home>/venvs/zotero/bin/zotero-mcp"
   env = { "ZOTERO_LOCAL" = "true", "ZOTERO_SEARCH_BACKEND" = "sqlite", "ZOTERO_API_KEY" = "" }
   ```

4. Start a new session and allow writing, once: say "authorize Zotero writes" (the
   agent calls `zotero_authorize_local_writes`), switch to Zotero and click
   **Always Allow** within a minute.
5. Check it: say "run the Zotero preflight". Codex asks you to approve that run: its
   sandbox reaches no local server. It must end in `VERDICT: OK`; a `FAIL`
   line names what to fix. Then the agent asks the server itself
   (`zotero_write_capabilities`), which must answer `Mode: local` and `Web API
   credentials: not set`; anything else: write nothing. Outside Claude Code the
   preflight prints `WARN mcp-config`, since it cannot read your tool's config: there
   only the second answer shows that step 3 is right. `mcp-` lines there are about
   Claude Code's config, not your tool's.
6. Optional, only for the preflight's file check: a read-only `ZOTERO_API_KEY`
   and `ZOTERO_LIBRARY_ID` exported in your shell, never in the MCP env.

**No WebDAV server?** Metadata, tags and collections still work; attaching files does
not. In Settings > Sync > File Syncing clear the box "Sync attachment files in My
Library using": otherwise Zotero uploads a file attached by mistake to zotero.org, its
default. That stops file syncing for your whole My Library; if you use Zotero's own
storage on purpose, leave the box alone, and in both cases the agent attaches nothing.
The preflight then ends in `VERDICT: ASK_USER` with a `sync-target` line: if
that is the only one, say "work without attachments". The agent logs that as your
decision and does not ask again. PDFs stay in the repo's `paper/library/pdfs/`.

The `zotero` skill runs `rk guide zotero`, which holds the tested procedure; the
agent runs the preflight again before the first write of each session. In Claude Code, teammates that touch Zotero run as
`research-kit:zotero-worker`; the other three tools have no such agent type. At any
doubt the agent stops and asks you. Group libraries get tags, not attachments (WebDAV serves only My Library).

## Other optional tools

In Claude Code the `superpowers` plugin (`/plugin install superpowers@claude-plugins-official`)
and the third-party [grill-me skill](https://www.skills.sh/mattpocock/skills/grill-me)
help the `software` kind's design talk. The kit names no skill pack for Codex, Mistral
Vibe or opencode: there the agent runs each stage by hand from the kind file. Where
Serena MCP is set up, it gives teammates symbol navigation.
[rea](https://github.com/morluto/rea), a static-analysis MCP for binaries, can help
`reverse-eng` (vet it before installing).
