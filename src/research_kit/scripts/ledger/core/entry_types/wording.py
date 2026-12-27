"""Which decision another one replaces, read out of its own words."""

from __future__ import annotations

import re

# "replaces D-3", "superseding the rule of D-3 and D-4": an active verb, a few words,
# the ids; not in a question
_REPLACES_RE: re.Pattern[str] = re.compile(
    r"\b(?i:supersed|replac|overrid)(?i:es|ing)\b[^.;\n]{0,30}?"
    r"\b(D-[1-9][0-9]*(?:(?:, | and )D-[1-9][0-9]*)*)\b(?![^.;\n]*\?)"
)
# words in quotes are a mention; an apostrophe inside a word opens no quote
_QUOTED_RE: re.Pattern[str] = re.compile(
    r"\"[^\"\n]*\"|`[^`\n]*`|(?<!\w)'[^\n]*?'(?!\w)"
)
_CLAUSE_END_RE: re.Pattern[str] = re.compile(r"[.!?]\s|[;(\n]")
_DOUBT_RE: re.Pattern[str] = re.compile(
    r"\b(?:not|no|never|without|instead|rather|whether|if|should|would|could|might"
    r"|may|cannot)\b|n't\b",
    re.I,
)


def says_replaces(text: str) -> list[str]:
    """The decision ids that `text` says it replaces, in order. No claim when the clause
    before the verb holds a denial or a condition: an older rule shown once too often
    is better than one that is hidden (D-244). The sure way is rk supersede."""
    plain: str = _QUOTED_RE.sub(" ", text)
    return [
        x
        for m in _REPLACES_RE.finditer(plain)
        if not _DOUBT_RE.search(_CLAUSE_END_RE.split(plain[: m.start()])[-1])
        for x in re.findall(r"D-[0-9]+", m[1])
    ]
