# S-10: a session in a linked worktree works on the main checkout's ledger.
# The main repo holds pm/ (local-only, so the worktree has none). Needs git.
START: dict = {"hook_event_name": "SessionStart", "source": "startup"}

SCENARIO = {
    "id": "S-10",
    "title": "a session in a linked worktree uses the main ledger and handoff folder",
    "tags": ["current"],
    "source": "rk_hook.py _worktree_ledger, _pm_root; test-handoff-hook.sh",
    "needs": ["git"],
    "budget_s": 30.0,
    "setup": {"preset": "empty", "git": True, "worktree": "wt"},
    "steps": [
        {"do": "rk", "as": "A", "cwd": "repo",
         "argv": ["add", "task", "main task", "--note", "n",
                  "--desc", "A task made in the main checkout."],
         "expect": {"exit": 0, "out_has": ["logged T-1"]}},
        {"do": "hook", "name": "handoff-start", "as": "A", "cwd": "wt", "stdin": START,
         "expect": {"out_has": ["rk()", "main task"]}},
        {"do": "rk", "as": "A", "cwd": "wt", "repo_flag": False,
         "argv": ["add", "task", "task from the worktree", "--note", "n",
                  "--desc", "Made from inside the linked worktree."],
         "expect": {"exit": 0, "out_has": ["logged T-2"],
                    "files": {"../wt/pm/ledger.jsonl": "absent"},
                    "ledger": {"lines": 2, "ids": ["T-1", "T-2"]}}},
        {"do": "hook", "name": "handoff-pre", "as": "A", "cwd": "wt",
         "stdin": {"hook_event_name": "PreCompact", "trigger": "auto"},
         "expect": {"files": {"pm/handoffs/compact/auto-*.md": "exists",
                              "../wt/pm/handoffs": "absent"}}},
        {"do": "hook", "name": "handoff-start", "as": "B", "cwd": "repo", "stdin": START,
         "expect": {"out_has": ["main task", "task from the worktree"]}},
    ],
}
