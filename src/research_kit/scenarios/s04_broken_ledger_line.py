# S-04: the hooks survive a broken ledger line (a hand edit, a merge conflict marker).
# The prompt hook never reads the ledger; the start hook prints the tool's error and
# still gives the agent the rk() line; rk refuses to write and leaves the bytes alone.
SCENARIO = {
    "id": "S-04",
    "title": "prompt and start hooks survive a broken ledger line",
    "tags": ["current"],
    "source": "rk_hook.py prompt / handoff start; test_bad_line_fails_loudly; design C16",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "stage-open"},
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
         "expect": {"out_has": ["rk()", "not a JSON line"],
                    "out_re": [r"pm/ledger\.jsonl:\d+"], "max_s": 5}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "x", "--note", "n", "--desc", "d"],
         "expect": {"exit": 1, "ledger": {"unchanged": True, "parses": False}}},
        {"do": "rk", "argv": ["doctor"],
         "expect": {"exit": 1, "out_re": [r"pm/ledger\.jsonl:\d+"]}},
    ],
}
