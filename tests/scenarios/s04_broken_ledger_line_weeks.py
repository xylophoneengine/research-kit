# S-04 in weekly files: a line that cannot be read is named with its file and number
# and stops nothing else; its bytes stay (R10). One file: s04_broken_ledger_line.py.
NAMED: str = r"pm/ledger/\d{4}/\d\d-W\d\d-ledger\.jsonl:\d+"

SCENARIO = {
    "id": "S-04w",
    "title": "weekly files: a broken ledger line is named and stops nothing else",
    "tags": ["current"],
    "source": "design R10",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "stage-open"},
    "steps": [
        {"do": "edit", "path": "pm/ledger.jsonl", "append": "{not json\n"},
        {"do": "hook", "name": "prompt", "as": "A",
         "stdin": {"hook_event_name": "UserPromptSubmit", "prompt": "hello there"},
         "expect": {"out_re": [NAMED], "max_s": 5}},
        {"do": "hook", "name": "prompt", "as": "A",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "get ready for compact"},
         "expect": {"out_has": ["surviving-compaction"], "max_s": 5}},
        {"do": "hook", "name": "handoff-start", "as": "B",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"out_has": ["rk()", "software-demo"], "max_s": 5}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "x", "--note", "n", "--desc", "d"],
         "expect": {"exit": 0, "files": {"pm/ledger.jsonl": "has:{not json\n"}}},
        {"do": "rk", "argv": ["list", "--all"],
         "expect": {"out_has": ["S-1", "E-1", "T-1"]}},
        {"do": "rk", "argv": ["doctor"],
         "expect": {"exit": 0, "out_has": ["SOFT"], "out_re": [NAMED]}},
    ],
}
