# Development

[Back to the README](../README.md)

## Layout

- `src/research_kit/`: the `rk` package: the core modules and their tests
  (`scripts/`), the `AGENTS.md` and kind templates (`template/`), the viewer
  (`ui/`, built bundle in `ui/dist/`), and `VERSION`.
- `plugins/research-kit/`: the plugin: skills, commands, agents, hooks, their
  tests and a scenario runner. It holds no copy of the core; it calls `rk`.
- `plugins/research-kit-lit/`: the Zotero add-on.

Try a local change without installing: `claude --plugin-dir plugins/research-kit`.
The viewer needs only Python to run; npm is needed only to rebuild it from
`src/research_kit/ui/`.

## Tests and the release gate

```
git config core.hooksPath scripts/githooks   # once per clone: pushes run the checks
bash scripts/release_check.sh                # the release gate by hand
bash scripts/test-release-check.sh           # tests for the gate
```

The gate stops at the first failure: plugin and `rk` versions differ or were
not bumped; a changed template without a new stamp; the `AGENTS.md` template
over 24 KiB; a plugin file, README or guide page that names a core file by
path; a scan of what a push publishes for personal data (home paths, email
addresses, secrets); any test suite under `plugins/`, `scripts/` or
`src/`; `claude plugin validate`. To release, bump `src/research_kit/VERSION`
and the plugin's `version` together.

To change a generic rule, edit the template, bump its stamp line and the
version, release, then run `/rk-sync` in each repo.
