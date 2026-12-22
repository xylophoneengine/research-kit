# I-2: the same question was asked twice and answered the opposite way, because the
# first answer (a user decision) was not in front of the agent that drafted the second
# question. Shape: a user decision on "when to do X" with its reason; later a session
# wants to ask "now or at stage end?" in other words. All content invented.
#
# Mechanism (design v2 1.2): question pointers (C15). The ledger-guard hook now matches
# the tool AskUserQuestion; the text of the question is looked up; in the default mode
# `inform` the records arrive as additionalContext (no permissionDecision) and the
# same question is not pointed at twice (`q:<hash>` in the shown table). The deny mode
# (RK_RECALL_ASK=deny) is a switch and is not tested here.
# Also: the later session's start brief lists the decision (C12) and `rk find` with the
# question in other words ranks it first (C7); `rk show` gives the stored reason.
# The question hook runs in a session that did not start with the decision in its brief
# (pointers skip what was shown), so it is another fresh session.
SCENARIO = {
    "id": "I-2",
    "title": "an earlier answer to a question is put before the question is asked",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-2; design v2 1.2: C15, C12, C7",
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
                  "Rule files are synced at the phase boundary, before phase two",
                  "--owner", "user",
                  "--note", "Reason: no teammate then holds old rules at the "
                            "boundary.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Within a stage the rule files are synced when a phase "
                            "ends, so the next phase starts on the new rules."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "Stage notes are archived after each stage",
                  "--owner", "lead", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "Notes of a finished stage move into its archive."],
         "expect": {"exit": 0, "out_has": ["logged D-2"]}},
        # C15: the lead drafts the question; the hook sees the tool call
        {"do": "hook", "as": "C", "name": "ledger-guard",
         "stdin": {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion",
                   "tool_input": {"questions": [{
                       "question": "Should the repo rules be synced now or when "
                                   "the stage closes?",
                       "header": "Sync timing",
                       "options": [{"label": "Now"}, {"label": "At stage close"}],
                   }]}},
         "expect": {"exit": 0, "out_has": ["[rk recall]", "D-1", "additionalContext"],
                    "out_lacks": ["permissionDecision", "D-2"],
                    "out_bytes_max": 900}},
        # the same question again: nothing more
        {"do": "hook", "as": "C", "name": "ledger-guard",
         "stdin": {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion",
                   "tool_input": {"questions": [{
                       "question": "Should the repo rules be synced now or when "
                                   "the stage closes?",
                       "header": "Sync timing",
                       "options": [{"label": "Now"}, {"label": "At stage close"}],
                   }]}},
         "expect": {"exit": 0, "out_empty": True}},
        # a later session starts: the decision is in its brief
        {"do": "hook", "as": "B", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "resume"},
         "expect": {"exit": 0, "out_re": [r"^- D-1 user"], "out_bytes_max": 9500}},
        # the agent looks up the question (words differ from D-1)
        {"do": "rk", "as": "B",
         "argv": ["find", "should the repo rules be synced now or when the stage "
                          "closes"],
         "expect": {"exit": 0, "out_re": [r"(?s)\AD-1 in-force"]}},
        {"do": "rk", "as": "B", "argv": ["show", "D-1"],
         "expect": {"exit": 0, "out_has": ["no teammate then holds old rules"]}},
    ],
}
