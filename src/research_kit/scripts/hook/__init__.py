"""The hooks of research-kit: the one implementation of their rules, `rk hook EVENT`.

The code stands in the parts below; each imports only parts named before it, and `main`,
the entry, comes last. Who needs a name of a part imports that part. This file imports
none.
  base: what every part uses: harness, input and answer, rk and git calls, repo and
      cache files, the files only rk writes; all state of a call
  shell: a shell line read as the shell reads it: words, commands, wrappers, Python
      code; it judges nothing
  team: the rule for a teammate's shell line, and which commands only read
  delete: the verdict on a shell line: deletes, lost work, ledger writes, a commit
  session: start block, compaction, session records, kit notice, prompt, recall
  files: the guards of a tool call: shell line, patch, spawn, ledger files, briefs
  vibe: Mistral Vibe's input and output, its text typed into a process
  main: the start, the events, the dispatch, and what follows a crash
"""
