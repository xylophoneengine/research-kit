"""The ledger store of research-kit: pm/ledger.jsonl, an append-only event log.

The code stands in the parts below; each imports only parts named before it, and `cli`,
the entry, comes last. Who needs a name of a part imports that part. This file imports
none: a hook loads only the parts it asks.
  model: what an entry is, its events folded, how an id is found
  numbers: one number that two computers gave to two entries
  rules: config, and the stamps of the rule files
  inputs: checks of what a command was given
  status: the state of an entry as it is shown, the queue, pm/STATUS.md
  store: reading and writing the ledger file, its lock
  git: everything that asks git
  mend: a second ledger file is joined, and what changed is told
  refs: the files an entry names
  decisions: what follows from a decision
  record: why a stage was opened, its result, the record of a closed one
  stages: a stage is opened, claimed, renamed
  sessions: the chats of a stage
  views: list, show, search, recent, render
  entries: add and import
  changes: start, close, drop, reopen, staged, land, set, supersede
  checks: doctor and the brief check
  stage_close: the result of a stage, and its close
  teardown: the worktrees and branches of finished tasks
  cli: the commands, their options and `main`; what a line of the ledger file holds
"""
