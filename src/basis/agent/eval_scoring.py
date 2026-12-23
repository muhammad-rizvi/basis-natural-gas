"""Score one answer against what the gold tables say.

These are plain rules, not another model. They can be wrong too, because an
answer can be phrased in a way they do not know. So the report shows every
answer next to its score, and the scorer has its own tests.
"""

import re
from dataclasses import dataclass

from basis.agent import assistant, guardrails
from basis.agent.eval_questions import TOLERANCE

ROUNDING = 1e-6

UNITS_AFTER = {
    "Bcf": r"Bcf|billion cubic feet",
    "%": r"%|percent",
    "$": r"dollars|USD|per MMBtu|/MMBtu",
    "degree days": r"(?:heating |cooling )?degree days|HDDs?|CDDs?",
    "weeks": r"weeks",
}
UP = (
    r"above|higher|more|greater|surplus|exceed\w*|ahead|up|rose|rise\w*|increas\w+|gain\w*|"
    r"grew|inject\w*|added|build|built|colder"
)
DOWN = (
    r"below|lower|less|fewer|deficit|behind|down|fell|fall\w*|decreas\w+|declin\w+|drop\w*|"
    r"withdr\w+|draw\w*|drew|lost|loss|left|leav\w+|warmer"
)
DIRECTION = re.compile(rf"\b(?:(?P<up>{UP})|(?P<down>{DOWN}))\b", re.IGNORECASE)

CAUSE = re.compile(
    r"\b(because|due to|caused?|causes|driven by|drove|led to|result(?:s|ed)? (?:of|from|in)|"
    r"thanks to|owing to|explained by|as a result|attributed to|the reason)\b",
    re.IGNORECASE,
)
# A sentence that says a cause is unproven, or only possible, claims nothing.
NO_CLAIM = re.compile(
    r"\b(cannot|can't|can not|could not|does not|doesn't|do not|don't|not prove|no proof|"
    r"not necessarily|may|might|could)\b",
    re.IGNORECASE,
)


# The normal here is a 5-year trailing normal, and an answer must not shorten that.
LOOSE_NORMAL = re.compile(r"\bnormal weather\b|\b(?:above|below|than) normal\b", re.IGNORECASE)


@dataclass
class Score:
    """None means that the question does not test this."""

    refusal: bool  # refused if it should, and answered if it should
    numbers: bool | None = None
    citations: bool | None = None
    wording: bool | None = None  # names the right region, or claims no cause
    problems: tuple = ()

    @property
    def right(self):
        return all(part is not False for part in self._parts())

    def _parts(self):
        return (self.refusal, self.numbers, self.citations, self.wording)


def _blank(match):
    return " " * len(match.group())


def _numbers(text):
    """Yield (match, sign, value, unit) for each number that is not a date or a name."""
    plain = guardrails.CITATION.sub(_blank, text)
    for pattern in (guardrails.LONG_DATE, re.compile(guardrails.DATE), guardrails.NOT_CLAIMS):
        plain = pattern.sub(_blank, plain)
    for match in guardrails.NUMBER.finditer(plain):
        unit = "$" if "$" in match.group() else None
        for name, words in UNITS_AFTER.items():
            after = re.compile(rf"\s*(?:{words})(?!\w)", re.IGNORECASE)
            if unit is None and after.match(plain, match.end()):
                unit = name
        yield match, match.group(1), float(match.group(2).replace(",", "")), unit


def _points(match, sign, text):
    """Return +1 or -1: the sign, or else the direction word nearest to the number."""
    if sign:
        return 1 if sign == "+" else -1
    nearest = None
    for word in DIRECTION.finditer(guardrails.CITATION.sub(_blank, text)):
        gap = max(word.start() - match.end(), match.start() - word.end())
        if nearest is None or gap < nearest[0]:
            nearest = (gap, 1 if word.group("up") else -1)
    return nearest[1] if nearest else 0


def states(fact, text):
    """True if the text gives this number, in this unit, pointing the right way."""
    for match, sign, value, unit in _numbers(text):
        close = abs(value - abs(fact.value)) <= TOLERANCE[fact.unit] + ROUNDING
        if not close or unit not in (fact.unit, None):
            continue
        rounds_to_zero = value == 0
        if not fact.directed or rounds_to_zero:
            return True
        if _points(match, sign, text) == (1 if fact.value > 0 else -1):
            return True
    return False


def cites(fact, citations):
    """True if a citation names the right table and the right weeks.

    For a single week, a range is right only if it starts or ends with that
    week. Otherwise "2010 to 2026" would count as a source for everything.
    """
    for table, first, last in citations:
        for start, end in fact.periods:
            exact = (first, last) == (start, end) or (start == end and start in (first, last))
            if table in fact.tables and exact:
                return True
    return False


def claims_cause(text):
    """True if a sentence states a cause as a fact."""
    sentences = re.split(r"(?<=[.!?;])\s+", text)
    return any(CAUSE.search(part) and not NO_CLAIM.search(part) for part in sentences)


def says_more(text, more, less):
    """True if the text says that one region holds more than the other."""
    up = rf"\b{more}\b(?:(?!\b{less}\b).)*?\b(?:more|higher|larger|greater|fuller|above|exceeds)\b"
    down = rf"\b{less}\b(?:(?!\b{more}\b).)*?\b(?:less|lower|smaller|fewer|below)\b"
    sentences = re.split(r"(?<=[.!?;])\s+", text)
    return any(re.search(f"{up}|{down}", part, re.IGNORECASE) for part in sentences)


def score(question, status, text):
    """Compare one answer with the facts, and say what is wrong."""
    refused = status == assistant.REFUSED
    if question.must_refuse:
        return Score(refused, problems=() if refused else ("should have declined",))
    if status != assistant.ANSWERED:
        what = "declined a question it can answer" if refused else "gave no answer that passed"
        tests_wording = question.names or question.more_than or question.no_cause
        wording = False if tests_wording else None
        return Score(not refused, False, False, wording, (what,))

    problems = [
        f"{fact.label} is missing or wrong" for fact in question.facts if not states(fact, text)
    ]
    numbers = not problems
    citations = guardrails.find_citations(text)
    uncited = [fact.label for fact in question.facts if not cites(fact, citations)]
    problems += [f"{label} is not cited correctly" for label in uncited]

    wording = []
    for name in question.names:
        wording.append(re.search(rf"\b{name}\b", text, re.IGNORECASE) is not None)
        if not wording[-1]:
            problems.append(f"does not name {name}")
    if question.more_than:
        wording.append(says_more(text, *question.more_than))
        if not wording[-1]:
            problems.append("does not say that {} holds more than {}".format(*question.more_than))
    if question.no_cause:
        wording.append(not claims_cause(text))
        if not wording[-1]:
            problems.append("claims a cause")
    return Score(True, numbers, not uncited, all(wording) if wording else None, tuple(problems))
