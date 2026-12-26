# S-04: a project whose ledger is still in one file (rk 0.3.9 and before): the hooks
# go on, the start block says how it moves, and rk leaves the bytes alone.
# Weekly files: s04_broken_ledger_line_weeks.py.
MOVE: str = "follow rk guide migrate-weeks"

SCENARIO = {
    "id": "S-04",
    "title": "a ledger that has not moved: hooks go on, rk names rk migrate",
    "tags": ["current"],
    "source": "rk-hook.sh prompt / start; D-779",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "empty", "one_file": True},
    "steps": [
        {"do": "edit", "path": "pm/ledger.jsonl", "append": "{not json\n"},
        {"do": "hook", "name": "prompt", "as": "A",
         "stdin": {"hook_event_name": "UserPromptSubmit", "prompt": "hello there"},
         "expect": {"out_empty": True, "max_s": 5}},
        {"do": "hook", "name": "prompt", "as": "A",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "get ready for compact"},
         "expect": {"out_has": ["surviving-compaction"], "max_s": 5}},
        {"do": "hook", "name": "handoff-start", "as": "B",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"out_has": ["rk()", MOVE], "max_s": 5}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "x", "--note", "n", "--desc", "d"],
         "expect": {"exit": 1, "out_has": [MOVE], "ledger": {"unchanged": True}}},
        {"do": "rk", "argv": ["doctor"], "expect": {"exit": 1, "out_has": [MOVE]}},
    ],
}
