# S-07: the guards keep hands off the ledger bytes, and the allowed route (rk) stays
# open. A denied edit or delete leaves pm/ledger.jsonl byte-identical; `rk set` still
# works afterwards; the guards still deny after it.
EDIT: dict = {
    "tool_name": "Edit", "tool_input": {"file_path": "{repo}/pm/ledger.jsonl"}
}
WRITE: dict = {"tool_name": "Write",
               "tool_input": {"file_path": "{repo}/pm/ledger.jsonl", "content": "x"}}
RM: dict = {"tool_name": "Bash", "tool_input": {"command": "rm {repo}/pm/ledger.jsonl"}}

SCENARIO = {
    "id": "S-07",
    "title": "ledger guard and delete guard deny, rk stays the allowed route",
    "tags": ["current"],
    "source": "rk-hook.sh pre-tool (ledger and delete guard); test-ledger-guard.sh",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "stage-open"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "work item", "--note", "n", "--desc", "A work item."],
         "expect": {"exit": 0, "out_has": ["logged T-1"]}},
        {"do": "hook", "name": "ledger-guard", "as": "A", "stdin": EDIT,
         "expect": {"decision": "deny", "reason_has": ["rk"],
                    "ledger": {"unchanged": True}}},
        {"do": "hook", "name": "ledger-guard", "as": "A", "stdin": WRITE,
         "expect": {"decision": "deny", "ledger": {"unchanged": True}}},
        {"do": "hook", "name": "guard-delete", "as": "A", "stdin": RM,
         "expect": {"decision": "deny", "files": {"pm/ledger.jsonl": "exists"},
                    "ledger": {"unchanged": True}}},
        {"do": "rk", "as": "A",
         "argv": ["set", "T-1", "--note", "touched through the tool"],
         "expect": {"exit": 0, "ledger": {"parses": True, "lines": 5}}},
        {"do": "hook", "name": "ledger-guard", "as": "A", "stdin": EDIT,
         "expect": {"decision": "deny", "ledger": {"unchanged": True}}},
        {"do": "hook", "name": "guard-delete", "as": "A", "stdin": RM,
         "expect": {"decision": "deny", "files": {"pm/ledger.jsonl": "exists"}}},
    ],
}
