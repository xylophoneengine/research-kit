# I-3: many merge commits against a standing rule ("no merge commits, the dev branch
# moves only by fast-forward after review"), found only at stage close. Shape: a user
# decision in force and pinned (standing) that rules who merges and how; later a team
# plan goes against it. All content invented.
#
# Mechanism (design v2 1.2): (a) the rule is a pinned decision (`--pin`): the start
# brief lists it under `pinned:` (C12); a prompt that plans against it, in other words,
# gets a [rk recall] pointer (C14); `rk find merge commit` finds it first (C7), and
# `rk inforce` lists it.
# STRETCH, not steps here (the design marks them stretch and nothing builds them
# today; a step would fail for ever and block the XPASS flip): (b) the teammate brief
# (`rk inforce --task T-n`, R-7) and (c) a shell command pointer for pinned decisions
# (`kind="command"`, I-3c) for `git merge --no-ff <branch>`.
SCENARIO = {
    "id": "I-3",
    "title": "a plan against a standing rule meets the rule; search finds it",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-3; design v2 1.2: C12, C14, C7 (b, c stretch)",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-demo", "--open",
                  "--desc", "A demo stage for the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision",
                  "No merge commits: the dev branch moves only by fast-forward "
                  "after review",
                  "--owner", "user", "--pin",
                  "--note", "Standing rule since the first stage.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Nobody makes a merge commit. Workers commit only in "
                            "their own worktrees; the dev branch moves by "
                            "fast-forward once the review has passed."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "The viewer opens in a dark theme by default",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Colour choice for the browser view."],
         "expect": {"exit": 0, "out_has": ["logged D-2"]}},
        # C12: a fresh session starts; the pinned rule is in the `pinned:` tier
        {"do": "hook", "as": "B", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_has": ["[rk brief]", "pinned:"],
                    "out_re": [r"^- D-1 user"], "out_bytes_max": 9500}},
        # C14 (a): another fresh session plans against the rule, in other words
        {"do": "hook", "as": "C", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Team plan: one expert, four seniors, two critics. "
                             "Each one works in a worktree and the lead merges "
                             "all results into dev."},
         "expect": {"exit": 0, "out_has": ["[rk recall]"],
                    "out_re": [r"^- D-1 \[pin\] user"], "out_lacks": ["- D-2 "],
                    "out_bytes_max": 700}},
        # D-243: a pinned decision is pointed at again even where the start block
        # showed it (session B got it in its brief above), marked [pin]
        {"do": "hook", "as": "B", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Team plan: one expert, four seniors, two critics. "
                             "Each one works in a worktree and the lead merges "
                             "all results into dev."},
         "expect": {"exit": 0, "out_has": ["[rk recall]"],
                    "out_re": [r"^- D-1 \[pin\] user"], "out_lacks": ["- D-2 "],
                    "out_bytes_max": 700}},
        # C7: the rule is found by its own topic
        {"do": "rk", "as": "C", "argv": ["find", "merge commit"],
         "expect": {"exit": 0, "out_re": [r"(?s)\AD-1 in-force"]}},
        {"do": "rk", "as": "C", "argv": ["inforce", "merge", "dev"],
         "expect": {"exit": 0, "out_re": [r"^D-1 in-force "],
                    "out_lacks": ["D-2 "]}},
    ],
}
