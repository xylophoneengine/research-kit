# Papers and Zotero

[Back to the README](../README.md)

## The paper and thesis kinds

The `paper` kind runs its literature and writing stages on the
[academic-research-skills](https://github.com/Imbad0202/academic-research-skills)
plugin (ARS); the `thesis` kind reuses the same pipeline. Install it with
`/plugin marketplace add Imbad0202/academic-research-skills`, then install the
plugin. The first session in a paper repo checks that it is there.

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

## Zotero

Part of the research-kit plugin since 0.3.2 (before: the `research-kit-lit`
add-on): a skill that drives [Zotero](https://www.zotero.org) through the
[Zotero MCP server](https://github.com/54yyyu/zotero-mcp). Its one hard rule:
**PDFs and other files never go to zotero.org storage** (the quota is small);
they sync through your own WebDAV server.

Setup, once per machine:

1. Zotero desktop: Settings > Sync > File Syncing = WebDAV (your server), and
   Settings > Advanced > allow other applications to communicate with Zotero.
2. Install the server in its own environment, for example
   `python3 -m venv ~/venvs/zotero && ~/venvs/zotero/bin/pip install zotero-mcp-server`.
3. Register it in local mode, with the SQLite search and an empty API key (the
   empty key gives the MCP no way to zotero.org):

   ```
   claude mcp add zotero -s user \
     -e ZOTERO_LOCAL=true -e ZOTERO_SEARCH_BACKEND=sqlite -e ZOTERO_API_KEY= \
     -- ~/venvs/zotero/bin/zotero-mcp
   ```

4. Optional, only for the preflight's file check: a read-only `ZOTERO_API_KEY`
   and `ZOTERO_LIBRARY_ID` exported in your shell, never in the MCP env.

The `zotero` skill runs `rk guide zotero`, which holds the tested procedure,
with a preflight script your main session runs before the first write of each session. The script ships with rk;
`rk guide zotero` prints its path. In Claude Code, teammates that touch Zotero run as
`research-kit:zotero-worker`. At any doubt the agent stops and asks
you. Group libraries get tags, not attachments (WebDAV serves only My Library).

## Other optional tools

The `superpowers` plugin (`/plugin install superpowers@claude-plugins-official`)
and the third-party [grill-me skill](https://www.skills.sh/mattpocock/skills/grill-me)
help the `software` kind's design talk; Serena MCP gives teammates symbol
navigation; [rea](https://github.com/morluto/rea), a static-analysis MCP for
binaries, can help `reverse-eng` (vet it before installing).
