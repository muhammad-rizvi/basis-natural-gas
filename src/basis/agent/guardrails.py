"""Check an answer against the rows it came from, before anyone sees it.

A prompt can ask a model to cite its sources. It cannot make sure. So this code
reads the finished answer, and every number must be in a row that the model was
really shown, from the table and week it cites.

What this cannot catch: a real number with the wrong description, such as last
year's level called this year's, numbers written as words, or a claim about
causes. The SQL is shown with every answer for that reason.
"""

import re
from datetime import datetime

from basis import charts, quality
from basis.agent import tools

CANNOT_ANSWER = "CANNOT ANSWER:"

DATE = r"\d{4}-\d{2}-\d{2}"
CITATION = re.compile(rf"\[(\w+),\s*({DATE})(?:\s*(?:to|,)\s*({DATE}))?\]")
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
LONG_DATE = re.compile(rf"\b({MONTHS}) (\d{{1,2}}),? (\d{{4}})\b")
# Things with digits in them that are names or dates, not claims about the data.
NOT_CLAIMS = re.compile(
    rf"\b5-year|\bLower 48\b|\b65\s?°F|^\s*\d+[.)]\s|\b(?:{MONTHS}) \d{{1,2}}\b"
    r"|\b20[0-3]\d(?:-\d\d)?\b(?![\d,.]*\d)(?!\s*(?:Bcf|degree|%))",
    re.MULTILINE,
)
NUMBER = re.compile(r"(?<![\w.,])([-+−]?)\$?(\d[\d,]*(?:\.\d+)?)")


def find_citations(text):
    """Return each citation as (table, first date, last date)."""
    return [(table, first, last or first) for table, first, last in CITATION.findall(text)]


def _iso(match):
    month, day, year = match.groups()
    return f"{datetime.strptime(f'{month} {day} {year}', '%B %d %Y'):%Y-%m-%d}"


def _matches(sign, digits, value):
    """True if a number in the text is this value, rounded as the text rounds it."""
    shown = float(digits.replace(",", ""))
    decimals = len(digits.partition(".")[2])
    if sign and (sign == "+") != (value >= 0):
        return False
    return abs(abs(value) - shown) <= 0.5 * 10**-decimals + 1e-9


def _supports(row, citations, regions):
    """True if a row is what the line cites: same table, same weeks, same region."""
    cited = any(
        table in row.tables and row.periods and all(first <= day <= last for day in row.periods)
        for table, first, last in citations
    )
    return cited and (not regions or not row.regions or bool(row.regions & regions))


def _exists(citation, evidence):
    """True if a tool returned rows from this table for both ends of the citation."""
    table, first, last = citation
    weeks = set().union(*(row.periods for row in evidence if table in row.tables))
    return first <= last and {first, last} <= weeks


def find_problems(text, evidence):
    """Return what is wrong with an answer, in words the model can act on."""
    refusing = text.startswith(CANNOT_ANSWER)
    problems = []
    if not text.strip():
        return ["The answer is empty"]
    if not refusing and not find_citations(text):
        return ["There is no citation. Cite as [table, YYYY-MM-DD]"]

    seen_dates = set().union(*(row.dates for row in evidence))
    for line in text.splitlines():
        citations = find_citations(line)
        for citation in citations:
            if not _exists(citation, evidence):
                problems.append("No tool returned a row for [{}, {} to {}]".format(*citation))
        plain = CITATION.sub(" ", line)
        if not refusing:
            try:
                dates = {_iso(match) for match in LONG_DATE.finditer(plain)}
            except ValueError:
                dates = {"an impossible date"}
            for day in sorted((dates | set(re.findall(DATE, plain))) - seen_dates):
                problems.append(f"The date {day} is not in any tool result")
        plain = re.sub(DATE, " ", LONG_DATE.sub(" ", plain))
        regions = tools.regions_in(plain)
        rows = [row for row in evidence if _supports(row, citations, regions)]
        for sign, digits in NUMBER.findall(NOT_CLAIMS.sub(" ", plain)):
            if not any(_matches(sign, digits, n) for row in rows for n in row.numbers):
                problems.append(f"{sign}{digits} is not in the rows cited on its line")
    return problems


def usable_citations(evidence):
    """List what could be cited, to help the model correct itself."""
    weeks = {}
    for row in evidence:
        for table in row.tables:
            weeks.setdefault(table, set()).update(row.periods)
    return [
        f"[{table}, {min(days)}]" if len(days) == 1 else f"[{table}, {min(days)} to {max(days)}]"
        for table, days in sorted(weeks.items())
        if days
    ]


def stale_notes(tables, today):
    """Say which data is out of date. The code adds this, so the model cannot forget."""
    notes = []
    newest = tables["storage_weekly"]["period_end"].max()
    if charts.is_behind(newest, today):
        notes.append(
            f"A newer storage report is out. This data ends with the week of {newest:%Y-%m-%d}."
        )
    for name, label in (("henry_hub_weekly", "Prices"), ("degree_days_weekly", "Weather")):
        last = tables[name]["period_end"].max()
        # A finished week can be 7 days older than the newest day in it.
        if (today - last.date()).days > quality.MAX_DAYS_BEHIND + 7:
            notes.append(f"{label} are old. The newest week is {last:%Y-%m-%d}.")
    if "forecast_next" in tables and tables["forecast_next"]["period_end"].iloc[0] <= newest:
        notes.append("The saved forecast is for a week that is already reported.")
    return notes
