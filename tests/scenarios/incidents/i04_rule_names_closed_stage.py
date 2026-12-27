# I-4: a standing rule named the session of a stage that had closed; nobody noticed for
# days. Shape: a pinned user decision in force that is linked to stage S-1 ("only the
# session running stage one moves the dev branch"); S-1 is closed with a sign-off; stage
# S-2 opens in a new session; that session starts. All content invented.
#
# Mechanism (design v2 1.2): HALF. The first half, the rule is in the start brief, is
# a must (C12): step 1. The second half, flagging that the rule's holder belongs to a
# closed stage (R-15), is NOT in the design ("needs the rule line as ledger data"):
# step 2 is that wish, written for the case where the rule IS ledger data with a stage
# link, as here. Its flag text is undesigned: the check accepts any D-1 line, or the
# line under it, that contains the word "closed". Expect it to stay XFAIL after step 1
# turns green; step 1 flips to a pass first.
# GAP on the merged v0.3 tree (step 7): the start block lists D-1 under `pinned:` with
# its description and no mark that S-1, the stage it is linked to, is closed.
# OUT OF REACH: the original rule lived as a hand-kept line in a rules file, not in
# the ledger; no ledger reader can see that line go stale.
SCENARIO = {
    "id": "I-4",
    "title": "a rule tied to a closed stage is listed, and flagged, at session start",
    "tags": ["incident", "target"],
    "source": "requirements-v03.md I-4; design v2 1.2: C12 (first half); flag: R-15",
    "needs": [],
    "budget_s": 30.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-first", "--open",
                  "--desc", "The first stage of the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision",
                  "Only the session running stage one moves the dev branch",
                  "--owner", "user", "--link", "S-1", "--pin",
                  "--note", "Standing rule while stage one runs.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "One session moves the dev branch, the one that runs "
                            "the first stage."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "First stage accepted", "--owner", "user",
                  "--link", "S-1", "--note", "n", "--desc", "Sign-off.",
                  "--then", "nothing:d", "--because", "d"],
         "expect": {"exit": 0, "out_has": ["logged D-2"]}},
        {"do": "rk", "as": "A",
         "argv": ["stage-close", "S-1", "--sign-off", "D-2", "--unchecked", "d"],
         "expect": {"exit": 0, "out_has": ["closed S-1"]}},
        {"do": "rk", "as": "B",
         "argv": ["add", "stage", "software-second", "--open",
                  "--desc", "The second stage of the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-2", "claimed S-2"]}},
        # step 1 (C12): the new session starts; the pinned rule is in its brief
        {"do": "hook", "as": "B", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_has": ["pinned:"],
                    "out_re": [r"^- D-1 user"], "out_bytes_max": 9500}},
        # step 2 (R-15, not designed): another new session is told the stage is closed
        {"do": "hook", "as": "C", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_re": [
             r"- D-1\b[^\n]*closed|- D-1\b[^\n]*\n[ \t]+[^\n]*closed",
         ]}},
    ],
}
