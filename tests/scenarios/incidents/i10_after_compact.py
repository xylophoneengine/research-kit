# I-10: after a compaction the lead did not know what was alive. Shape: a session claims
# a stage; two tasks run, with two different owners and long titles; one task is only
# open; a decision is logged; the session is compacted; its restart (source compact)
# must list the running tasks with owner and the FULL title, and say the state is
# unverified. All content invented.
#
# Mechanism (design v2 1.2, C20 and C19): the compact start block. First line
# `[rk focus] session <sid8> (after a compact: whether teammates and commands still run
# is unknown, check before acting)`, then `running (n):` with one line per task
# `- <ID> <owner> <age>: <title>` (titles clipped only past 100 characters, at a word
# end), then `[rk anchor]` with the decisions this session logged before the compact.
# Out of reach: whether the owners (agents) are really alive; the ledger holds no
# process information, so the line can only say it is unknown.
SCENARIO = {
    "id": "I-10",
    "title": "after a compact the running tasks are listed with owner and full title",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-10; design v2 1.2: C20, C19",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-demo", "--open",
                  "--desc", "A demo stage for the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task",
                  "Rewrite the importer so large inputs are read in chunks and "
                  "reported per chunk",
                  "--note", "n", "--desc", "The importer no longer reads whole files."],
         "expect": {"exit": 0, "out_has": ["logged T-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task",
                  "Write the checks for the chunked importer including a damaged "
                  "last chunk",
                  "--note", "n", "--desc", "Tests for the new importer."],
         "expect": {"exit": 0, "out_has": ["logged T-2"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "Document the importer options", "--note", "n",
                  "--desc", "Not started yet."],
         "expect": {"exit": 0, "out_has": ["logged T-3"]}},
        {"do": "rk", "as": "A", "argv": ["start", "T-1", "--owner", "worker1"],
         "expect": {"exit": 0, "out_has": ["started T-1"]}},
        {"do": "rk", "as": "A", "argv": ["start", "T-2", "--owner", "worker2"],
         "expect": {"exit": 0, "out_has": ["started T-2"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "Large inputs are read in chunks of one megabyte",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "The chunk size of the importer is one megabyte."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        # the compacted session starts again (same session id, source compact)
        {"do": "hook", "as": "A", "name": "handoff-post",
         "stdin": {"hook_event_name": "SessionStart", "source": "compact"},
         "expect": {"exit": 0, "out_has": [
             "running (2):",
             "Rewrite the importer so large inputs are read in chunks and "
             "reported per chunk",
             "Write the checks for the chunked importer including a damaged "
             "last chunk",
             "[rk anchor]",
         ], "out_re": [
             r"\[rk focus\][^\n]*after a compact[^\n]*unknown",
             r"(?m)^- T-1 worker1 \S+: Rewrite the importer",
             r"(?m)^- T-2 worker2 \S+: Write the checks",
             r"(?m)^- D-1 user",
         ], "out_bytes_max": 9500}},
    ],
}
