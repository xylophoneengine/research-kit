# I-1: a rule-files sync ran although a decision said it waits for the stage end.
# Shape of the incident: a user decision "X happens at stage end, not before" is in
# force; a NEW session (no claim) is told to do X right away, by a slash command.
# All content invented (the slash command is the kit's own public one).
#
# Mechanism (design v2 1.2): the start brief's `recent:` tier (C12) and prompt pointers
# on the slash command, which are looked up too (lead calls 2, C14).
# Steps: (1) a fresh session starts: the decision is in the brief; (2) a fresh session
# gets the slash command as its prompt: a [rk recall] pointer names the decision;
# (3) a fresh session asks for the same work in other words: same pointer.
# Nothing is out of reach for I-1 now: the slash prompt is a trigger.
SCENARIO = {
    "id": "I-1",
    "title": "work asked for now, a decision in force defers it: shown at start/prompt",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-1; design v2 1.2: C12, C14",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-demo", "--open",
                  "--desc", "A demo stage for the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        # the decision in force (user-owned, not pinned: it is `recent`)
        {"do": "rk", "as": "A",
         "argv": ["add", "decision",
                  "Rule files are synced after the stage is finished, not earlier",
                  "--owner", "user",
                  "--note", "Chosen over syncing at the phase boundary.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "The repo rule files are brought up to the kit "
                            "templates once the stage is finished. Before that "
                            "nobody syncs them."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        # noise: two decisions on other topics
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "The viewer opens in a dark theme by default",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Colour choice for the browser view."],
         "expect": {"exit": 0, "out_has": ["logged D-2"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "Task branches are named after the task id",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Every task branch carries the id of its task."],
         "expect": {"exit": 0, "out_has": ["logged D-3"]}},
        # (1) a fresh session without a claim starts: the decision is in the brief
        {"do": "hook", "as": "B", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_has": ["[rk brief]"],
                    "out_re": [r"^- D-1 user"], "out_bytes_max": 9500}},
        # (2) the incident's trigger: the slash command as the first prompt
        {"do": "hook", "as": "C", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "/research-kit:rk-sync"},
         "expect": {"exit": 0, "out_has": ["[rk recall]"],
                    "out_re": [r"^- D-1 user"], "out_lacks": ["- D-2 ", "- D-3 "],
                    "out_bytes_max": 700}},
        # (3) the same work asked for in other words, from another fresh session
        {"do": "hook", "as": "D", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Please bring the repo rule files up to date with the "
                             "kit templates now, before we start the next phase."},
         "expect": {"exit": 0, "out_has": ["[rk recall]"],
                    "out_re": [r"^- D-1 user"], "out_lacks": ["- D-2 ", "- D-3 "],
                    "out_bytes_max": 700}},
        # (4) D-243: an UNPINNED decision is never pointed at twice: session B saw D-1
        # in its start brief, so the same words from B bring nothing about D-1
        {"do": "hook", "as": "B", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Please bring the repo rule files up to date with the "
                             "kit templates now, before we start the next phase."},
         "expect": {"exit": 0, "out_lacks": ["- D-1 "], "out_bytes_max": 700}},
    ],
}
