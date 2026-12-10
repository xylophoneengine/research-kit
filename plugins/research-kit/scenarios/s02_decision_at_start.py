# S-02 (target): the same decision is shown to session B at plain session start.
# Today the start block holds the kit line, claim lines, `spec:` lines and the open
# list only. The design (3.7 a) adds a `[rk brief]` block with decisions in force.
# Flips to XPASS when the hooks lane lands it; then change the tag to "current".
SCENARIO = {
    "id": "S-02",
    "title": "decision in session A is shown to session B at session start",
    "tags": ["target"],
    "source": "design-v03-prototype.md 3.7 (a); C12, C13",
    "needs": [],
    "budget_s": 20.0,
    "setup": {"preset": "stage-open"},
    "steps": [
        {"do": "rk", "as": "A",
         "argv": ["add", "decision", "Use sqlite for the search index",
                  "--owner", "user", "--note", "n",
                  "--desc", "The search index is a sqlite file because it is in "
                            "the standard library."],
         "expect": {"exit": 0, "out_has": ["logged D-1"]}},
        {"do": "hook", "as": "B", "name": "handoff-start",
         "stdin": {"hook_event_name": "SessionStart", "source": "startup"},
         "expect": {"out_has": ["[rk focus]", "[rk brief]"],
                    "out_re": [r"^- D-1 .*Use sqlite for the search index"],
                    "out_max_chars": 9500}},
    ],
}
