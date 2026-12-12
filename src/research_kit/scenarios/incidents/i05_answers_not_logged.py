# I-5: design decisions were written only into a document at the end of the session,
# not into the ledger, until the user asked. Shape: three user answers to option
# questions in a row, no decision logged by that session in between. All content
# invented.
#
# Reachable (target): by the third answer, or at the next stop, the session is told
# "3 answers, 0 decisions logged by you; log them (rk add decision ...)". Design v2
# 1.2: STRETCH (R-14, "a line at the third answered question since this session's last
# decision event", 3.7 stretch triggers); no C-number, the scenario is its check. The
# expectation is pinned loosely: the output of the third prompt must mention a count
# of 3, the word "decision" and "ledger". Whoever builds it tunes text and regex.
# The no_event key (a ledger expectation of the runner plan, 3.2 addition d) states the
# situation: the session has written no decision event.
# OUT OF REACH: telling a user ANSWER from any other prompt. A hook sees prompt text
# only; the scenario counts every prompt of the session, so it can only approximate "k
# answers". An answer given inside a tool dialog (no prompt event) is not seen at all.
SCENARIO = {
    "id": "I-5",
    "title": "three answers and no decision logged: the session is told at the third",
    "tags": ["incident", "target"],
    "source": "requirements-v03.md I-5; design v2 1.2: stretch R-14 (no C-number)",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "design-demo", "--open",
                  "--desc", "A design stage for the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        {"do": "hook", "as": "A", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Option two, the second one: keep the notes in several "
                             "small files, one per purpose."},
         "expect": {"exit": 0,
                    "ledger": {"no_event": {"ev": "add", "type": "decision",
                                            "sid": "A"}}}},
        {"do": "hook", "as": "A", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "Yes, go with the local search and no extra service "
                             "for the first version."},
         "expect": {"exit": 0,
                    "ledger": {"no_event": {"ev": "add", "type": "decision",
                                            "sid": "A"}}}},
        {"do": "hook", "as": "A", "name": "prompt",
         "stdin": {"hook_event_name": "UserPromptSubmit",
                   "prompt": "The first one, A: the overview page is built from the "
                             "ledger on demand."},
         "expect": {"exit": 0, "out_bytes_max": 700,
                    "out_re": [r"(?is)\A(?=.*(\b3\b|three))(?=.*decision)"
                               r"(?=.*ledger)"],
                    "ledger": {"no_event": {"ev": "add", "type": "decision",
                                            "sid": "A"}}}},
    ],
}
