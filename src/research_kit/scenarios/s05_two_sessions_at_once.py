# S-05: two sessions write at the same moment, a third session starts in the middle.
# All ids survive, the file parses, every line is whole, the reader gets a full block.
# Extends test_concurrent_appends (20 identical adds) to mixed commands plus a hook.


def _tasks(who: str, first: int, n: int) -> list[dict]:
    return [
        {"do": "rk", "as": who,
         "argv": ["add", "task", f"task {who.lower()}{first + i}", "--note", "n",
                  "--desc", "A task added while another session writes."],
         "expect": {"exit": 0, "out_has": ["logged T-"]}}
        for i in range(n)
    ]


SCENARIO = {
    "id": "S-05",
    "title": "two sessions add at once, all ids survive, a reader is not hurt",
    "tags": ["current"],
    "source": "test_concurrent_appends; rk-hook.sh start; design C21",
    "needs": [],
    "budget_s": 30.0,
    "setup": {"preset": "stage-open"},
    "steps": [
        {"do": "par", "expect": {
            "all_exit": 0,
            "ledger": {"parses": True, "unique_ids": True, "lines": 17,
                       "events": {"add": 16},  # 2 and 1 of them: E-1 of the preset
                       "ids": [f"T-{i}" for i in range(1, 13)] + ["D-1", "D-2"]}},
         "steps": [
             *_tasks("A", 1, 6),
             *_tasks("B", 1, 6),
             {"do": "rk", "as": "B",
              "argv": ["add", "decision", "Parallel decision one", "--owner", "user",
                       "--note", "n", "--desc", "Logged while others write.",
                       "--then", "nothing:d", "--because", "d"],
              "expect": {"exit": 0}},
             {"do": "rk", "as": "A",
              "argv": ["add", "decision", "Parallel decision two", "--owner", "user",
                       "--note", "n", "--desc", "Logged while others write.",
                       "--then", "nothing:d", "--because", "d"],
              "expect": {"exit": 0}},
             {"do": "hook", "as": "C", "name": "handoff-start",
              "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
              "expect": {"out_has": ["rk()"], "out_lacks": ["error:"]}},
         ]},
        {"do": "rk", "argv": ["doctor"], "expect": {"exit": 0}},
    ],
}
