# S-09: a 5,000-entry ledger (about 4 MB, generated at run time) stays within time and
# output budgets. Limits are 5 to 20 times the values measured on 2026-12-10 (python3
# 3.15: add 0.10 s, list 0.07 s, session start 0.26 s / 2.8 KB, after compact 0.32 s /
# 4.5 KB; the system Python 3.9 is about 3 times slower per rk process). They catch a
# 10x regression (a scan that became quadratic), not 20 %. Output must stay bounded.
START: dict = {"hook_event_name": "SessionStart", "source": "startup"}

SCENARIO = {
    "id": "S-09",
    "title": "a 5,000-entry ledger stays within time and output budgets",
    "tags": ["current"],
    "source": "design C13, C17; sr3 baseline 2026-12-10",
    "needs": [],
    "budget_s": 60.0,
    "setup": {"preset": {"big": 5000}},
    "steps": [
        {"do": "rk", "argv": ["doctor"], "expect": {"exit": 0, "max_s": 8}},
        {"do": "rk", "argv": ["list"], "expect": {"out_max_chars": 6000, "max_s": 2}},
        {"do": "rk", "argv": ["search", "generated"],
         "expect": {"out_max_chars": 9000, "max_s": 3}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "one more", "--note", "n", "--desc", "d"],
         "expect": {"exit": 0, "max_s": 3, "ledger": {"parses": True, "lines": 5001}}},
        {"do": "hook", "name": "handoff-start", "as": "B", "stdin": START,
         "expect": {"out_max_chars": 6000, "max_s": 4}},
        {"do": "hook", "name": "handoff-pre", "as": "B",
         "stdin": {"hook_event_name": "PreCompact"}, "expect": {"max_s": 5}},
        {"do": "hook", "name": "handoff-post", "as": "B",
         "stdin": {"hook_event_name": "SessionStart", "source": "compact"},
         "expect": {"out_max_chars": 8000, "max_s": 5}},
        {"do": "hook", "name": "prompt", "as": "B", "repeat": 5,
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "look at generated entry number {n}"},
         "expect": {"max_s": 1}},
    ],
}
