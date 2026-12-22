# S-01: a decision made in session A reaches session B after a compact.
# Shape of what the hook shows today (0.2.10 behaviour, kept in v0.3): the compact
# block ends with `rk recent -n 15`, which lists the new entry. All content invented.
SCENARIO = {
    "id": "S-01",
    "title": "decision in session A is shown to session B after a compact",
    "tags": ["current"],
    "source": "rk-hook.sh post-compact (recent block); design C19",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "stage-open"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "Use sqlite for the search index",
                  "--owner", "user", "--note", "n",
                  "--then", "nothing:d", "--because", "d",
                  "--desc", "The search index is a sqlite file because it is in "
                            "the standard library."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "hook", "as": "B", "name": "handoff-post",
         "stdin": {"hook_event_name": "SessionStart", "source": "compact"},
         "expect": {"out_has": ["rk()", "add D-1", "Use sqlite for the search index"],
                    "out_re": [r"^stage: none claimed by this session"],
                    "out_max_chars": 6000}},
    ],
}
