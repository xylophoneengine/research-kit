# I-7: the user did not know a release had happened; the fact sat in a finished task
# (not a decision) and no entry was titled "release". Shape: stage one ends with a task
# that publishes a build and says in its note that it was the first public release;
# stage two then adds work that is on the dev branch and unreleased. The question
# "what was the last release, what is unreleased" must be answered from the ledger
# without reading git. All content invented.
#
# Mechanism (design v2 1.2, C24): a release is a `milestone` field on an entry
# (`rk set T-1 --milestone 0.1.0`); `rk story` prints a `releases:` line from it,
# then one block per stage; `rk find` still finds the task by the word "release" in
# its note. Not a hook: a query and the overview. The indented lines of the story are
# still moving, so the check pins only the `releases:` line, the stage ids, the task
# ids, the version and a date.
# OUT OF REACH: a hook. This incident is a human looking for an answer; nothing is
# injected. Whether a release happened in git but was never logged is not visible to
# any ledger reader.
SCENARIO = {
    "id": "I-7",
    "title": "last release and what is unreleased are answered by find and story",
    "tags": ["incident", "current"],
    "source": "requirements-v03.md I-7; design v2 1.2: C24 (milestone, releases:)",
    "needs": [],
    "budget_s": 30.0,
    "setup": {"preset": "empty"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-first", "--open",
                  "--desc", "The first stage of the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "Publish build 0.1.0 to the public repository",
                  "--note", "n", "--desc", "The tagged build goes to the public "
                                           "repository."],
         "expect": {"exit": 0, "out_has": ["logged T-1"]}},
        {"do": "rk", "as": "A", "argv": ["start", "T-1"],
         "expect": {"exit": 0, "out_has": ["started T-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["close", "T-1", "--note", "First public release, tag 0.1.0 pushed "
                                            "by the user.",
                  "--desc", "The first build is public; the stage can be signed "
                            "off."],
         "expect": {"exit": 0, "out_has": ["closed T-1"]}},
        # the release is marked on the task that published it
        {"do": "rk", "as": "A", "argv": ["set", "T-1", "--milestone", "0.1.0"],
         "expect": {"exit": 0, "out_has": ["updated T-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "First stage accepted", "--owner", "user",
                  "--link", "S-1", "--note", "n", "--desc", "Sign-off.",
                  "--then", "nothing:d", "--because", "d"],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["stage-close", "S-1", "--sign-off", "D-1", "--unchecked", "d"],
         "expect": {"exit": 0, "out_has": ["closed S-1"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "stage", "software-second", "--open",
                  "--desc", "The second stage of the scenario."],
         "expect": {"exit": 0, "out_has": ["logged S-2"]}},
        {"do": "rk", "as": "A",
         "argv": ["add", "task", "Rework the importer for large files", "--note", "n",
                  "--desc", "The importer reads large files in chunks."],
         "expect": {"exit": 0, "out_has": ["logged T-2"]}},
        {"do": "rk", "as": "A",
         "argv": ["close", "T-2", "--note", "Merged on the dev branch.",
                  "--desc", "The importer change is done and not released."],
         "expect": {"exit": 0, "out_has": ["closed T-2"]}},
        # the query a user (or the lead) would run before answering
        {"do": "rk", "as": "B", "argv": ["find", "what was the last release"],
         "expect": {"exit": 0, "out_has": ["T-1"]}},
        # the overview: the released task and the version, and the later work
        {"do": "rk", "as": "B", "argv": ["story"],
         "expect": {"exit": 0, "out_has": ["S-1", "S-2", "T-1", "0.1.0", "T-2"],
                    "out_re": [r"(?m)^releases: 0\.1\.0 \d{4}-\d{2}-\d{2}"]}},
        {"do": "rk", "as": "B", "argv": ["story", "--format", "json"],
         "expect": {"exit": 0, "out_has": ['"releases"', '"0.1.0"', "T-1"]}},
    ],
}
