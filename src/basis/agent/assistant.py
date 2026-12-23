"""Phase 6: answer a question about the gold tables.

run_loop() is the agent. Everything else is engineering around it: the cache
before it, the choice of model, and the log after it.
"""

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from basis.agent import cache, guardrails, router, tools
from basis.agent.client import LlmError, Usage

MAX_STEPS = 8
MAX_CORRECTIONS = 1
MAX_SECONDS = 60  # for each model, over all its rounds
LAST_STEP = "This is your last turn. Do not call a tool. Answer now from the results you have."

ANSWERED, REFUSED, WITHHELD, FAILED = "answered", "refused", "withheld", "failed"
STOPPED = "Stopped."
TOOK_OVER = "The small model took over this hard question."

RULES = f"""You are Basis, an assistant for U.S. natural gas data. Answer only from what the tools
return, never from memory. Your answer is checked by code, and it is not shown if a rule is broken.

Rules
- Look the numbers up with a tool first, even if you think you know them.
- Put a citation on every line that has a number: [table, YYYY-MM-DD] with the period_end of the
  row, or [table, YYYY-MM-DD to YYYY-MM-DD] with the first and last period_end of several weeks.
  When a result has cite_as, copy that.
- Every number you write must be in a tool result, on a row with the cited dates. Do not calculate
  yourself. Get differences, averages and counts from SQL. Keep the units: do not turn Bcf into Tcf.
- Only repeat a limit from the question, such as "above 3,000", if you also select it in the SQL.
- Round Bcf and degree days to whole numbers, prices to cents, and percentages to one decimal.
- Write numbers as digits. Write dates in full, like December 11, 2026.
- "Now", "this week" and "latest" mean the newest week in the table. Say which week that is.
- If no region is named, use region = 'Lower 48'. It already contains the five regions, so never
  add it to them. You may add regions to each other, with sum() in SQL.
- When you compare two numbers, say which way: above or below, more or less, rose or fell. After
  such a word, leave out the minus sign.
- Weather comparisons are with the "5-year trailing normal". Never write "normal weather",
  "above normal" or "below normal". Storage is compared with its "5-year average".
- For any forecast, call get_forecast. SQL cannot see forecasts. Give the forecast together with
  five_year_avg_change, and with its average miss in past years if the result has one. Say what
  each number is.
- The data can show that two things move together. It cannot prove that one causes the other. Say so
  when the user asks why.
- If the tools cannot answer, start with "{guardrails.CANNOT_ANSWER}" and say in one or two
  sentences what is missing. This covers other fuels, countries, futures, LNG, production, price
  forecasts, news, trading advice, and weeks outside the tables.
- Answer in 1 to 4 plain sentences that someone outside the energy industry understands.

Tables. Weeks run Saturday to Friday and period_end is the Friday. release_date is when the row
became public. Levels are EIA's current figures, which can include later corrections.
"""


@dataclass
class Answer:
    """An answer and everything needed to check it."""

    question: str
    text: str
    status: str
    route: str = ""
    route_reason: str = ""
    model: str = ""
    cache_hit: bool = False
    closest_match: float | None = None
    citations: list = field(default_factory=list)
    sql: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    chart: dict | None = None
    notes: list = field(default_factory=list)
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    paid_plan_cost: float | None = 0.0
    seconds: float = 0.0


def build_instructions(tables):
    """Return the rules plus the columns and dates of every table."""
    lines = [RULES]
    for name, about in tools.SQL_TABLES.items():
        table = tables[name]
        first, last = table["period_end"].min(), table["period_end"].max()
        lines.append(f"{name} ({first:%Y-%m-%d} to {last:%Y-%m-%d}): {about}")
        lines.append(f"  columns: {', '.join(table.columns)}")
    lines.append(f"regions: {', '.join(tools.REGIONS)}")
    lines.append("Five-year columns are blank before January 2015.")
    return "\n".join(lines)


def run_loop(client, model, instructions, question, gold, usage, steps):
    """Let the model use tools until it has an answer that passes the checks.

    1. Send the conversation to the model.
    2. If it asks for tools, run them, add the results, and go back to 1.
    3. If it answers, compare the answer with the evidence. A bad answer goes
       back once with the list of problems.

    steps collects what happened, so that the log can explain a failure.
    """
    messages = [
        {"role": "system", "content": instructions},
        {"role": "user", "content": question},
    ]
    results = []
    deadline = time.monotonic() + MAX_SECONDS
    corrections = 0
    text, status = "I could not finish this within the step limit.", WITHHELD

    for step in range(1, MAX_STEPS + 1):
        if step == MAX_STEPS:
            messages.append({"role": "user", "content": LAST_STEP})
        time_left = deadline - time.monotonic()
        message = client.chat(model, messages, tools.SCHEMAS, usage, time_left)
        messages.append(message)  # unchanged, because some providers sign their tool calls

        if message.get("tool_calls"):
            for call in message["tool_calls"]:
                result = gold.run(call["function"]["name"], call["function"]["arguments"])
                results.append(result)
                outcome = result.content.get("error", "ok")
                steps.append(
                    f"{call['function']['name']} {call['function']['arguments']}: {outcome}"
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result.content, ensure_ascii=False),
                    }
                )
            continue

        draft = (message.get("content") or "").strip()
        evidence = [row for result in results for row in result.evidence]
        problems = guardrails.find_problems(draft, evidence)
        if not problems:
            text = draft
            status = REFUSED if draft.startswith(guardrails.CANNOT_ANSWER) else ANSWERED
            break
        steps.append(f"answer rejected: {draft} | {'; '.join(problems)}")
        if corrections == MAX_CORRECTIONS:
            text = (
                "I am not showing this answer, because part of it does not match the data: "
                + "; ".join(problems)
            )
            break
        corrections += 1
        usable = ", ".join(guardrails.usable_citations(evidence)) or "none, so use a tool first"
        messages.append(
            {
                "role": "user",
                "content": f"Fix these problems and answer again: {'; '.join(problems)}. "
                f"The tool results so far can be cited as: {usable}",
            }
        )

    charts = [result.chart for result in results if result.chart]
    return {
        "text": text,
        "status": status,
        "citations": guardrails.find_citations(text) if status == ANSWERED else [],
        "sql": [result.sql for result in results if result.sql],
        "chart": charts[-1] if charts and status == ANSWERED else None,
    }


class Assistant:
    def __init__(self, client, gold_dir, agent_dir, report=lambda text: None):
        """report is called with a short text when a model starts working."""
        self._report = report
        self._client = client
        self._gold = tools.GoldTools(gold_dir)
        self._instructions = build_instructions(self._gold.tables)
        self._log = agent_dir / "requests.jsonl"
        self.version = self._version(gold_dir)
        self._cache = cache.SemanticCache(agent_dir / "cache.jsonl", self.version)

    def _version(self, gold_dir):
        """Return a fingerprint of the data, the models and the instructions."""
        settings = self._client.settings
        digest = hashlib.sha256(self._instructions.encode())
        digest.update(json.dumps(tools.SCHEMAS).encode())
        for name in (settings.small_model, settings.frontier_model, settings.embedding_model):
            digest.update(name.encode())
        for name in sorted(self._gold.tables):
            digest.update((gold_dir / f"{name}.parquet").read_bytes())
        return digest.hexdigest()[:16]

    def ask(self, question, use_cache=True):
        """Answer one question and log what it took."""
        start = time.perf_counter()
        usage = Usage()
        route, reason = router.choose_route(question)
        answer = Answer(question, "", FAILED, route=route, route_reason=reason)
        try:
            self._answer(answer, usage, use_cache)
        except LlmError as error:
            answer.text = f"The AI provider did not answer. {error}"
        except KeyboardInterrupt:
            answer.text = STOPPED
        if answer.status in (ANSWERED, REFUSED):
            today = datetime.now(UTC).date()
            answer.notes += guardrails.stale_notes(self._gold.tables, today)
        for name, value in asdict(usage).items():
            setattr(answer, name, value)
        answer.seconds = round(time.perf_counter() - start, 2)
        self._write_log(answer)
        return answer

    def _answer(self, answer, usage, use_cache):
        saved, vector = None, None
        if use_cache:
            saved, vector = self._look_up(answer, usage)
        if saved:
            answer.cache_hit = True
            result = saved
        else:
            result = self._ask_model(answer, usage)
        for name, value in result.items():
            setattr(answer, name, value)
        worth_saving = answer.status in (ANSWERED, REFUSED) and not answer.notes
        if vector and not saved and worth_saving:
            self._cache.save(answer.question, vector, {**result, "model": answer.model})

    def _look_up(self, answer, usage):
        saved = self._cache.same_words(answer.question)
        if saved:
            answer.closest_match = 1.0
            return saved, None
        try:
            vector = self._client.embed(answer.question, usage)
        except LlmError as error:
            answer.notes.append(f"The cache was skipped. {error}")
            return None, None
        saved, answer.closest_match = self._cache.closest(answer.question, vector)
        return saved, vector

    def _ask_model(self, answer, usage):
        settings = self._client.settings
        hard = answer.route == router.HARD
        answer.model = settings.frontier_model if hard else settings.small_model
        parts = (self._instructions, answer.question, self._gold, usage, answer.steps)
        self._report(f"Asking {answer.model}, for up to {MAX_SECONDS} seconds...")
        try:
            return run_loop(self._client, answer.model, *parts)
        except LlmError as error:
            # Used up for today, overloaded, or too slow: a checked answer from the
            # small model is better than none.
            if not hard:
                raise
            answer.model = settings.small_model
            answer.steps.append(f"{error}. Switched to {answer.model}")
            answer.notes.append(f"{TOOK_OVER} {error}")
            self._report(f"{error}. Asking {answer.model}...")
            return run_loop(self._client, answer.model, *parts)

    def _write_log(self, answer):
        entry = {"asked_at": datetime.now(UTC).isoformat(timespec="seconds"), **asdict(answer)}
        entry["chart"] = answer.chart is not None
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
