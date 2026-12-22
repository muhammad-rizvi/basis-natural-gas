"""Decide which model gets a question.

These are plain rules, not another model. A rule is free, instant and easy to
explain, and the free plan allows only about 20 strong-model requests a day.
"""

import re

from basis.agent.tools import regions_in

SIMPLE, HARD = "simple", "hard"
MAX_SIMPLE_WORDS = 30

REASONING = re.compile(
    r"\b(why|explain|because|caus\w+|relationship|correlat\w+|trend\w*|pattern\w*|analy\w+|"
    r"summar\w+|unusual\w*|drive[ns]?|impact|affect\w*|should)\b",
    re.IGNORECASE,
)
SECOND_PART = re.compile(r"\?.*\w.*\?|\band (what|how|why|does|did|is|which)\b", re.IGNORECASE)


def choose_route(question):
    """Return simple or hard, and the reason."""
    word = REASONING.search(question)
    if word:
        return HARD, f"asks for reasoning ('{word.group(0).lower()}')"
    if SECOND_PART.search(question):
        return HARD, "has more than one part"
    if len(regions_in(question)) > 1:
        return HARD, "compares regions"
    if len(question.split()) > MAX_SIMPLE_WORDS:
        return HARD, f"is longer than {MAX_SIMPLE_WORDS} words"
    return SIMPLE, "looks like a single lookup"
