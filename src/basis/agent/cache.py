"""Remember answers, and reuse one when a new question means the same thing.

An embedding turns a question into a list of numbers, so that questions with
similar meanings point in similar directions. Cosine similarity compares the
directions: 1 means the same.

Similar is not the same, though. "Storage in the East" and "storage in the
Midwest" differ by one word and have different answers. So two questions must
also agree on their key facts: regions, numbers, months, and words like
highest or lowest.
"""

import json
import re

import numpy as np

from basis.agent.tools import regions_in

# Set from the first evaluation run, which is little evidence. Seven reworded
# questions scored 0.837 to 0.974. The closest question that needed another answer
# ("... in Texas?") scored 0.871, so this limit alone is not enough protection.
# Too strict costs one request. Too loose gives a wrong answer.
MIN_SIMILARITY = 0.88

# Words in one group mean the same here. Swapping groups changes the answer.
KEY_WORDS = {
    "high": r"highest|maximum|max|most|peak|largest|biggest|greatest",
    "low": r"lowest|minimum|min|least|smallest",
    "above": r"above|over|surplus|more than",
    "below": r"below|under|deficit|less than",
    "in": r"injection\w*|injected|build|added",
    "out": r"withdraw\w*|withdrew|draw|pulled",
    "heating": r"heating|hdds?|cold\w*",
    "cooling": r"cooling|cdds?|hot\w*|warm\w*",
    "price": r"prices?|cost\w*|henry hub",
    "forecast": r"forecast\w*|predict\w*|expect\w*|next (?:week|report)",
    "future": r"will|future|tomorrow|next (?:month|year|winter|summer)|coming",
    "average": r"averages?|normal|mean|usual",
    "last year": r"last year|year ago|year earlier",
    "last week": r"last week|previous week|week before",
    "change": r"chang\w+|rise|rose|fall|fell|drop\w*|increas\w+|decreas\w+",
    "chart": r"charts?|plots?|graphs?|draw me",
    "why": r"why|explain|cause\w*|reason\w*",
    "not": r"not|never|without|except|excluding",
    "count": r"how many|how often|number of",
}
# Basis has no data by state, so a question about one is never the same question.
STATES = (
    r"\b(alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|"
    r"hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|"
    r"michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|"
    r"new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|"
    r"rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|"
    r"west virginia|wisconsin|wyoming)\b"
)
MONTH = (
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"(?:uary|ruary|ch|il|e|y|ust|t|tember|ober|ember)?\b"
)


def key_facts(question):
    """Return the parts of a question that must match exactly."""
    text = question.lower()
    facts = regions_in(question)
    text = text.replace("lower 48", " ").replace("five", "5")
    facts |= set(re.findall(MONTH, text)) | set(re.findall(r"\d+(?:\.\d+)?", text))
    facts |= set(re.findall(STATES, text))
    facts |= {name for name, words in KEY_WORDS.items() if re.search(rf"\b(?:{words})\b", text)}
    # Someone who names no region means the total.
    return facts - {"Lower 48"}


def cosine_similarity(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    size = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / size) if a.shape == b.shape and size else 0.0


class SemanticCache:
    """Answers saved in one file.

    version identifies the data, the models and the instructions. When any of
    them changes, the old answers stop counting, so new data is never answered
    with last week's numbers.
    """

    def __init__(self, path, version):
        self._path = path
        self._version = version
        self._entries = []
        if path.is_file():
            entries = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
            self._entries = [entry for entry in entries if entry["version"] == version]

    def same_words(self, question):
        """Find an identical question, which needs no embedding."""
        words = question.lower().split()
        for entry in self._entries:
            if entry["question"].lower().split() == words:
                return entry["answer"]
        return None

    def closest(self, question, vector):
        """Return the saved answer that is close enough, or None, and the best similarity."""
        facts = key_facts(question)
        comparable = [entry for entry in self._entries if key_facts(entry["question"]) == facts]
        scored = [(cosine_similarity(vector, entry["vector"]), entry) for entry in comparable]
        if not scored:
            return None, None
        similarity, entry = max(scored, key=lambda pair: pair[0])
        return (entry["answer"] if similarity >= MIN_SIMILARITY else None), similarity

    def save(self, question, vector, answer):
        self._entries.append(
            {"version": self._version, "question": question, "vector": vector, "answer": answer}
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(entry, ensure_ascii=False) for entry in self._entries]
        self._path.write_text("\n".join(lines) + "\n", encoding="utf-8")
