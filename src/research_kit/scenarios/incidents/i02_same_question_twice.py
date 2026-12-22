# I-2: the same question was asked twice and answered the opposite way, because the
# first answer (a user decision) was not in front of the agent that drafted the second
# question. Shape: a user decision on "when to do X" with its reason; later a session
# wants to ask "now or at stage end?" in other words. All content invented.
#
# Mechanism (D-640): the ledger-guard hook matches the tool AskUserQuestion; a session
# that ran no ledger search since the user last wrote is refused once, with the line
# that names the search; after a search, or asked again, the call passes.
# Also: the later session's start brief lists the decision (C12) and `rk find` with the
# question in other words ranks it first (C7); `rk show` gives the stored reason.
SCENARIO = {
    "id": "I-2",
    "title": "an earlier answer is looked up before the same question is asked",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-2; D-640; design v2 1.2: C12, C7",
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
        # the user writes, the lead drafts the question; the hook sees the tool call
        {"do": "hook", "as": "C", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit", "prompt": "go on"},
         "expect": {"exit": 0, "out_empty": True}},
        {"do": "hook", "as": "C", "name": "ledger-guard",
         "stdin": {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion",
                   "tool_input": {"questions": [{
                       "question": "Should the repo rules be synced now or when "
                                   "the stage closes?",
                       "header": "Sync timing",
                       "options": [{"label": "Now"}, {"label": "At stage close"}],
                   }]}},
         "expect": {"exit": 0, "decision": "deny",
                    "reason_has": ["No ledger search since the user's last message",
                                   "rk find TEXT"],
                    "out_bytes_max": 900}},
        # the search it names finds the earlier answer
        {"do": "rk", "as": "C", "argv": ["find", "sync the rule files", "--limit", "1"],
         "expect": {"exit": 0, "out_re": [r"\AD-1 in-force"]}},
        # the same question again: it passes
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
