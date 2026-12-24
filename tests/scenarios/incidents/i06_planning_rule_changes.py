# I-6: planning was handed to an ad-hoc agent; the user expected to be asked about the
# architect role. The rule in force CHANGES in time: first "ask the user, then use the
# architect", later a decision turns it around. Shape: two states in time, one trigger.
# All content invented.
#
# Mechanism (design v2 1.2): the rule is a pinned decision in the start brief (C12) on
# both states; "in force follows the date" because the index is built from the ledger
# as it stands (C10). Three phases in one scenario (no "variants" key needed), the same
# trigger text each time from a fresh session (a session sees a pointer once):
#   1. the first rule is in force: brief and prompt pointer name D-1;
#   2. `rk supersede` turns it around (D-3, inherits the pin): brief and pointer name
#      D-3 and never D-1;
#   3. a later decision added by plain `rk add` SAYS it supersedes D-3 (QW-1 shape: the
#      old one stays in force): `rk inforce` ends with a `suspect:` line (C10), and the
#      brief marks D-3 "(D-4 says it replaces this)".
# STRETCH, not a step: the lead's Agent spawn as the trigger (kind="brief", R-7).
SCENARIO = {
    "id": "I-6",
    "title": "the rule in force changes in time; a replaced rule is not presented",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-6; design v2 1.2: C12, C10 (spawn: stretch)",
    "needs": [],
    "budget_s": 40.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-demo", "--open",
                  "--desc", "A demo stage for the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision",
                  "Planning of the work items goes to the architect role, the user "
                  "is asked first",
                  "--owner", "user", "--pin", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Before any plan for a stage is written, ask the user "
                            "whether the architect role plans the work items."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "The viewer opens in a dark theme by default",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Colour choice for the browser view."],
         "expect": {"exit": 0, "out_has": ["logged D-2"]}},
        # phase 1: brief and prompt meet the first rule
        {"do": "hook", "as": "B", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_has": ["pinned:"], "out_re": [r"^- D-1 user"]}},
        {"do": "hook", "as": "C", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Have an agent write the plan for the first work item "
                             "of this stage."},
         "expect": {"exit": 0, "out_has": ["[rk recall]"],
                    "out_re": [r"^- D-1 \[pin\] user"], "out_lacks": ["- D-2 "],
                    "out_bytes_max": 700}},
        # phase 2: the turn-around (the new decision inherits the pin)
        {"do": "rk", "as": "A",
         "argv": ["supersede", "D-1",
                  "One-on-one by default: the lead plans the stage with the user, "
                  "a team only when the user calls one",
                  "--owner", "user", "--note", "Turns the earlier rule around.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "The work items of a stage are planned by the lead "
                            "together with the user; no architect role unless the "
                            "user asks for a team."],
         "expect": {"exit": 0, "out_has": ["logged D-3", "supersedes D-1"],
                    "ledger": {"status": {"D-1": "superseded", "D-3": "done"}}}},
        {"do": "hook", "as": "D", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_has": ["pinned:"], "out_re": [r"^- D-3 user"],
                    "out_lacks": ["- D-1 "]}},
        {"do": "hook", "as": "E", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Have an agent write the plan for the first work item "
                             "of this stage."},
         "expect": {"exit": 0, "out_has": ["[rk recall]"],
                    "out_re": [r"^- D-3 \[pin\] user"],
                    "out_lacks": ["- D-1 ", "- D-2 "], "out_bytes_max": 700}},
        {"do": "rk", "as": "E", "argv": ["inforce", "plan", "work", "items"],
         "expect": {"exit": 0, "out_re": [r"^D-3 in-force "],
                    "out_lacks": ["D-1 ", "suspect:"]}},
        # phase 3: a decision that only SAYS it replaces D-3 (plain add, D-3 stays)
        {"do": "rk", "as": "A",
         "argv": ["add", "decision",
                  "Planning goes back to the architect role (supersedes D-3)",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "The architect role plans the work items again."],
         "expect": {"exit": 0, "out_has": ["logged D-4"],
                    "ledger": {"status": {"D-3": "done", "D-4": "done"}}}},
        {"do": "rk", "as": "E", "argv": ["inforce"],
         "expect": {"exit": 0,
                    "out_re": [r"(?m)^suspect: D-3 still in force, D-4 says it "
                               r"replaces it"]}},
        {"do": "hook", "as": "F", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_has": ["(D-4 says it replaces this)"]}},
    ],
}
