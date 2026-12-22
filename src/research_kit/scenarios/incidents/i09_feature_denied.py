# I-9: a lead told the user that a feature did not exist, after one refused call, and
# closed tasks whose work was not yet on the base branch although a "staged" status
# exists. Shape: a decision in force states the lifecycle (work on a branch is staged,
# not closed, until it is landed); a refused `rk set T-1 --status running` follows.
# All content invented.
#
# GAP on the merged v0.3 tree (step 5): the refusal prints only `error: --status
# running: set gives a status to a stage only; for T-1 use start, staged, land, close,
# drop, shelve or reopen`; it does not name D-1, the decision in force that rules the
# lifecycle.
# Step 1 is today's behaviour: the refusal already names the commands that do exist
# ("use start, staged, land, ..."); it passes now and pins that it stays. Step 2 is the
# target: the refusal also names the decision in force that rules the lifecycle. That
# can only come from rk itself (a hook sees no refused call's output); the design lane
# does not build it today, so this step is expected to stay XFAIL until someone does.
# OUT OF REACH: a hook on the refused call (hooks run before the call or after a tool
# result, and the design adds pointers for file edits only).
SCENARIO = {
    "id": "I-9",
    "title": "a refused status change names the lifecycle and the ruling decision",
    "tags": ["incident", "target"],
    "source": "requirements-v03.md I-9; design v2 1.2: outside the design (R-10), "
              "no C-number; step 2 is a wish for the ledger.py lane",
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
                  "Work waiting on a branch is staged, and closed only once landed",
                  "--owner", "user", "--note", "Lifecycle ruling.",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "A task whose work is not on the base branch is staged "
                            "(rk staged), then landed (rk land); close is for work "
                            "already on the base branch."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "Port the loader", "--note", "n",
                  "--desc", "The loader moves to the new format."],
         "expect": {"exit": 0, "out_has": ["logged T-1"]}},
        # today: the refusal lists what does exist
        {"do": "rk", "as": "A", "argv": ["set", "T-1", "--status", "running"],
         "expect": {"exit": 1, "out_has": ["use start", "staged", "land"],
                    "ledger": {"lines": 4}}},
        # target: and names the ruling
        {"do": "rk", "as": "A", "argv": ["set", "T-1", "--status", "running"],
         "expect": {"exit": 1, "out_has": ["D-1"], "ledger": {"lines": 4}}},
    ],
}
