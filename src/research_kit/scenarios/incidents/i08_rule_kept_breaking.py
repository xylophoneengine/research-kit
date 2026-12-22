# I-8: a decided rule ("every rk add carries a human description") kept being broken
# until the tool itself refused. Shape: the rule is a user decision in force; an add
# without a description is tried; a new session starts. All content invented.
#
# Design v2 1.2 puts I-8 and I-9 outside the design (R-10: the tool's own refusal
# texts). Step 2 here is only what the start brief (C12) gives for free.
# Step 1 is behaviour that exists today (the refusal; kit 0.2.10 and later); it passes
# now and pins that it stays. Step 2 is the target: a fresh session's start block lists
# the standing rule before it makes its first add.
# OUT OF REACH: a pointer at the tool call itself. `rk add ...` is a Bash call; the
# Bash hook is the delete guard and adds no pointers (design 3.7 d covers Edit / Write /
# MultiEdit). The refusal inside rk is the only same-turn signal, and it is not a hook.
SCENARIO = {
    "id": "I-8",
    "title": "an add without a description is refused; the rule is in the start block",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-8; design v2 1.2: outside the design (R-10), "
              "step 2 falls out of C12",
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
                  "Every new entry carries a description for a human reader",
                  "--owner", "user", "--note", "Seen skipped in another session.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "The description is full sentences: what, why and which "
                            "files, in words. The note stays the agent's trace."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        # today: the tool refuses an add without --desc (same turn, no hook needed)
        {"do": "rk", "as": "B", "argv": ["add", "task", "x", "--note", "y"],
         "expect": {"exit": 1, "out_has": ["--desc"],
                    "ledger": {"lines": 3}}},
        # target: a fresh session is told the standing rule at its start
        {"do": "hook", "as": "C", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"exit": 0, "out_re": [r"^- D-1\b"], "out_bytes_max": 9500}},
    ],
}
