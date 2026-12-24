# S-08: the brief check follows the ledger as it changes. A brief that names an open
# task passes and starts it; once the task is closed, the same brief is refused.
BRIEF: dict = {"tool_name": "Agent",
               "tool_input": {
                   "prompt": "You are sr1\nDELIVERABLE: notes/x.md\nTASK: T-1"}}
UNKNOWN: dict = {"tool_name": "Agent",
                 "tool_input": {"prompt": "You are sr1\nDELIVERABLE: x\nTASK: T-99"}}

SCENARIO = {
    "id": "S-08",
    "title": "a brief naming an open task passes; after the close it is refused",
    "tags": ["current"],
    "source": "rk brief-check; rk-hook.sh pre-tool; test-ledger-guard.sh",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "stage-open"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "work item", "--owner", "sr1", "--note", "n",
                  "--desc", "A work item for a teammate."],
         "expect": {"exit": 0, "out_has": ["logged T-1"]}},
        {"do": "hook", "name": "ledger-guard", "as": "A", "stdin": BRIEF,
         "expect": {"decision": "none", "ledger": {"status": {"T-1": "running"}}}},
        {"do": "hook", "name": "ledger-guard", "as": "A", "stdin": UNKNOWN,
         "expect": {"decision": "deny", "reason_has": ["T-99"],
                    "ledger": {"unchanged": True}}},
        {"do": "rk", "as": "A",
         "argv": ["close", "T-1", "--note", "done", "--desc", "The work item is done."],
         "expect": {"exit": 0, "ledger": {"status": {"T-1": "done"}}}},
        {"do": "hook", "name": "ledger-guard", "as": "A", "stdin": BRIEF,
         "expect": {"decision": "deny", "reason_has": ["T-1"],
                    "ledger": {"unchanged": True}}},
    ],
}
