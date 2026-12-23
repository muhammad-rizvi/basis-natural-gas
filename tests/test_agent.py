"""Tests for the assistant. A scripted fake stands in for the AI provider."""

import json
from datetime import date

import pandas as pd
import pytest
import requests

import made_up_bronze as made_up
from basis import config, forecast, transforms
from basis.agent import __main__ as cli
from basis.agent import assistant, cache, client, guardrails, router, tools

SETTINGS = config.LlmSettings("https://llm.test/v1", "secret-key", "small", "strong", "embedder")
NEWEST = made_up.LAST_DAY
LEVEL_SQL = (
    "SELECT period_end, region, level_bcf FROM storage_weekly "
    f"WHERE region = 'Lower 48' AND period_end = '{NEWEST}'"
)


@pytest.fixture(scope="module")
def gold_dir(tmp_path_factory):
    raw = made_up.storage(), made_up.henry_hub(), made_up.weather()
    tables = transforms.build_gold(transforms.build_silver(*raw))
    history = forecast.history(raw[0], made_up.originals({}), raw[2])
    tables["forecast_backtest"] = forecast.walk_forward(
        *history, first_week=pd.Timestamp("2016-05-06")
    )
    tables["forecast_next"] = forecast.next_week(*history, date(2016, 7, 1))
    folder = tmp_path_factory.mktemp("gold")
    transforms.save(tables, folder)
    return folder


@pytest.fixture(scope="module")
def gold(gold_dir):
    return tools.GoldTools(gold_dir)


@pytest.fixture(scope="module")
def level(gold):
    rows = gold.tables["storage_weekly"]
    rows = rows[(rows["region"] == "Lower 48") & (rows["period_end"] == NEWEST)]
    return int(rows["level_bcf"].iloc[0])


def call(name, **arguments):
    function = {"name": name, "arguments": json.dumps(arguments)}
    signature = {"google": {"thought_signature": "abc"}}
    tool_call = {
        "id": "1", "type": "function", "function": function, "extra_content": signature,
    }  # fmt: skip
    return {"role": "assistant", "content": None, "tool_calls": [tool_call]}


def say(text):
    return {"role": "assistant", "content": text}


class FakeClient:
    """Plays back prepared messages. An exception in the list is raised."""

    settings = SETTINGS

    def __init__(self, *messages, vectors=()):
        self.script = list(messages)
        self.vectors = dict(vectors)
        self.chats = []
        self.embedded = []

    def chat(self, model, messages, schemas, usage, seconds):
        self.chats.append((model, list(messages)))
        usage.add(model, 1000, 100)
        reply = self.script.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def embed(self, text, usage):
        self.embedded.append(text)
        usage.add("embedder", 10, 0)
        return self.vectors.get(text, [1.0, 0.0])


# SQL


def test_sql_returns_rows_and_evidence(gold, level):
    result = gold.run("query_gold_sql", json.dumps({"sql": LEVEL_SQL}))
    assert result.content["rows"] == [
        {"period_end": NEWEST, "region": "Lower 48", "level_bcf": level}
    ]
    assert result.evidence[0].periods == {NEWEST}
    assert result.sql == LEVEL_SQL


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE storage_weekly",
        "UPDATE storage_weekly SET level_bcf = 0",
        "WITH x AS (DELETE FROM storage_weekly RETURNING *) SELECT * FROM x",
        "SELECT period_end FROM storage_weekly; SELECT 1",
        "COPY storage_weekly TO 'stolen.csv'",
        "SET threads = 1",
        "SELECT * FROM read_text('.env')",
        "SELECT * FROM '.env'",
        "SELECT period_end, content FROM storage_weekly, read_text('.env')",
        "SELECT * FROM duckdb_settings()",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM forecast_next",
        "SELECT * FROM table_from_python",
        "SELECT nonsense FROM storage_weekly",
        "not sql",
        "",
    ],
)
def test_unsafe_or_broken_sql_is_refused(gold, sql):
    table_from_python = pd.DataFrame({"period_end": ["2016-01-01"]})
    assert len(table_from_python) == 1
    rows_before = len(gold.tables["storage_weekly"])
    result = gold.run("query_gold_sql", json.dumps({"sql": sql}))
    assert list(result.content) == ["error"]
    assert not result.evidence
    count = "SELECT max(period_end) AS w, count(*) AS n FROM storage_weekly"
    after = gold.query_gold_sql(count).content["rows"][0]
    assert after == {"w": NEWEST, "n": rows_before}


def test_sql_must_say_which_week(gold):
    result = gold.run("query_gold_sql", '{"sql": "SELECT avg(level_bcf) FROM storage_weekly"}')
    assert "period_end" in result.content["error"]


def test_sql_row_limit_is_stated(gold):
    result = gold.query_gold_sql("SELECT period_end, region FROM storage_weekly")
    assert len(result.evidence) == tools.MAX_ROWS
    assert "There are more" in result.content["note"]


def test_weeks_outside_the_table_give_no_evidence(gold):
    where = "FROM storage_weekly WHERE period_end > '2030-01-01'"
    for columns in ("period_end, level_bcf", "min(period_end), avg(level_bcf)"):
        result = gold.query_gold_sql(f"SELECT {columns} {where}")
        assert result.evidence == []
        assert "do not have this" in result.content["note"]


def test_a_slow_query_is_stopped(gold, monkeypatch):
    monkeypatch.setattr(tools, "MAX_SECONDS", 0.2)
    big = "range(10000000)"
    sql = f"SELECT max(period_end), sum(a.range * b.range) FROM storage_weekly, {big} a, {big} b"
    result = gold.run("query_gold_sql", json.dumps({"sql": sql}))
    assert "took over" in result.content["error"]
    assert gold.query_gold_sql(LEVEL_SQL).evidence


# Forecast and charts


def test_forecast_comes_with_baselines_and_its_miss(gold):
    result = gold.get_forecast()
    saved = gold.tables["forecast_next"].iloc[0]
    shown = result.content["forecast"]
    assert shown["period_end"] == "2016-07-01"
    assert shown["ridge_with_5yr_trailing_normal"] == pytest.approx(
        saved["ridge_normal_weather"], abs=0.001
    )
    assert {"five_year_avg_change", "persistence", "average_miss_apr_to_oct_past_years"} <= set(
        shown
    )
    assert result.content["backtest"]["weeks"] == 8
    assert result.content["cite_as"] == "[forecast_next, 2016-07-01]"
    assert shown["report_due"] == "2016-07-07"


def test_naming_the_coming_week_gives_the_same_forecast(gold):
    for week in ("2016-07-01", ""):
        assert gold.get_forecast(week).content == gold.get_forecast().content


def test_forecasts_with_actual_weather_are_never_shown(gold):
    for result in (gold.get_forecast(), gold.get_forecast("2016-06-24")):
        assert "actual_weather" not in json.dumps(result.content)
        assert "normal_weather" not in json.dumps(result.content)


def test_past_forecast_shows_what_happened(gold):
    shown = gold.get_forecast("2016-06-24").content["forecast"]
    row = gold.tables["forecast_backtest"].iloc[-1]
    assert shown["net_change_bcf"] == row["net_change_bcf"]
    assert (
        "No backtest" in gold.run("get_forecast", '{"week_ending": "2012-01-06"}').content["error"]
    )


def test_without_a_saved_forecast_the_tool_says_what_to_run(gold_dir, tmp_path):
    for name in tools.SQL_TABLES:
        (tmp_path / f"{name}.parquet").write_bytes((gold_dir / f"{name}.parquet").read_bytes())
    result = tools.GoldTools(tmp_path).run("get_forecast", "{}")
    assert "python -m basis.forecast" in result.content["error"]


@pytest.mark.parametrize("kind", ["storage", "weather", "price", "forecast"])
def test_every_chart_kind(gold, kind):
    result = gold.make_chart(kind)
    assert result.chart["title"] == f"Lower 48: {kind}"
    assert result.content["last_week"] == NEWEST


def test_bad_tool_requests_become_messages(gold):
    assert "no tool" in gold.run("delete_everything", "{}").content["error"]
    assert "arguments" in gold.run("make_chart", "{broken").content["error"]
    assert "arguments" in gold.run("make_chart", '{"color": "red"}').content["error"]
    assert (
        "region"
        in gold.run("make_chart", '{"kind": "storage", "region": "Texas"}').content["error"]
    )
    assert (
        "single region"
        in gold.run("make_chart", '{"kind": "price", "region": "East"}').content["error"]
    )


# Guardrails

ROWS = [
    tools.EvidenceRow(
        {"storage_weekly"},
        {
            "region": region, "period_end": "2026-12-11", "level_bcf": level,
            "net_change_bcf": -44, "surplus_pct": 6.25, "release_date": "2026-12-17",
        },
    )
    for region, level in (("Lower 48", 3756), ("East", 800))
]  # fmt: skip
CITE = "[storage_weekly, 2026-12-11]"


@pytest.mark.parametrize(
    "text",
    [
        f"The Lower 48 held 3,756 Bcf in the week ending December 11, 2026 {CITE}.",
        f"Storage fell by 44 Bcf and is 6.3% above its 5-year average {CITE}.",
        f"The net change was -44 Bcf, released 2026-12-17 {CITE}.",
        f"1. The East held 800 Bcf {CITE}.",
        f"In December 2026 storage was above average {CITE}.",
        "CANNOT ANSWER: Basis has no data for 2009-12-25 or on crude oil.",
    ],
)
def test_supported_answers_pass(text):
    assert guardrails.find_problems(text, ROWS) == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "empty"),
        ("Storage is 3,756 Bcf.", "no citation"),
        (f"Storage is 3,800 Bcf {CITE}.", "3,800 is not in the rows"),
        (f"Storage is 3,756.4 Bcf {CITE}.", "3,756.4 is not"),
        (f"The net change was +44 Bcf {CITE}.", "+44 is not"),
        (f"The East held 3,756 Bcf {CITE}.", "3,756 is not"),
        (f"It was full {CITE}.\nIt held 3,756 Bcf.", "3,756 is not"),
        ("It held 3,756 Bcf [storage_weekly, 2026-12-04].", "No tool returned"),
        ("It held 3,756 Bcf [henry_hub_weekly, 2026-12-11].", "No tool returned"),
        ("It held 3,756 Bcf [storage_weekly, 2026-12-17].", "No tool returned"),
        (f"On December 4, 2026 it held 3,756 Bcf {CITE}.", "2026-12-04 is not"),
        (f"On February 31, 2026 it held 3,756 Bcf {CITE}.", "impossible date"),
        (f"It held 2026 Bcf {CITE}.", "2026 is not"),
        ("CANNOT ANSWER: But oil costs about $70.", "70 is not"),
    ],
)
def test_unsupported_answers_are_caught(text, problem):
    assert problem in "; ".join(guardrails.find_problems(text, ROWS))


def test_a_range_covers_its_own_weeks_only():
    def week(day, level):
        return tools.EvidenceRow({"storage_weekly"}, {"period_end": day, "level_bcf": level})

    rows = [week("2026-11-27", 3900), week("2026-12-04", 3800), week("2026-12-11", 3756)]
    text = "It fell from {} to 3,756 Bcf [storage_weekly, 2026-12-04 to 2026-12-11]."
    assert guardrails.find_problems(text.format("3,800"), rows) == []
    assert "3,900" in guardrails.find_problems(text.format("3,900"), rows)[0]


def test_an_average_must_cite_all_its_weeks():
    values = {"first": "2022-01-07", "last": "2022-12-30", "average": 6.4}
    rows = [tools.EvidenceRow({"henry_hub_weekly"}, values)]
    good = "It averaged $6.40 [henry_hub_weekly, 2022-01-07 to 2022-12-30]."
    assert guardrails.find_problems(good, rows) == []
    assert guardrails.find_problems("It averaged $6.40 [henry_hub_weekly, 2022-12-30].", rows)


def test_stale_data_is_noted(gold):
    notes = guardrails.stale_notes(gold.tables, date(2016, 9, 1))
    assert "newer storage report" in notes[0]
    assert any(note.startswith("Prices are old") for note in notes)
    assert guardrails.stale_notes(gold.tables, date(2016, 7, 1)) == []


# Routing


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("How much gas is in storage in the East?", router.SIMPLE),
        ("What was the highest Henry Hub price in 2022?", router.SIMPLE),
        ("How far is storage from the 5-year average, at least in the Midwest?", router.SIMPLE),
        ("Why did storage fall so much last week?", router.HARD),
        ("How much gas is in storage, and what does the forecast say?", router.HARD),
        ("Which is fuller, the East or the Midwest?", router.HARD),
        ("Is there a relationship between price and surplus?", router.HARD),
    ],
)
def test_routes(question, route):
    assert router.choose_route(question)[0] == route


# Loop


def ask(fake, gold_dir, folder, question="How much gas is in storage?", **options):
    return assistant.Assistant(fake, gold_dir, folder).ask(question, **options)


def test_loop_runs_the_tool_and_returns_a_checked_answer(gold_dir, tmp_path, level):
    good = say(f"There were {level:,} Bcf in storage [storage_weekly, {NEWEST}].")
    request = call("query_gold_sql", sql=LEVEL_SQL)
    fake = FakeClient(request, good)
    answer = ask(fake, gold_dir, tmp_path)
    assert (answer.status, answer.model, answer.route) == ("answered", "small", "simple")
    assert answer.citations == [("storage_weekly", NEWEST, NEWEST)]
    assert answer.sql == [LEVEL_SQL]
    assert (answer.requests, answer.input_tokens, answer.output_tokens) == (3, 2010, 200)
    assert any("newer storage report" in note for note in answer.notes)  # made-up data ends in 2016

    second_request = fake.chats[1][1]
    assert second_request[2] is request  # sent back untouched, signature included
    assert second_request[3]["role"] == "tool"
    assert str(level) in second_request[3]["content"]

    logged = json.loads((tmp_path / "requests.jsonl").read_text())
    assert logged["route"] == "simple"
    assert logged["requests"] == 3
    assert "secret-key" not in json.dumps(logged)


def test_a_wrong_number_gets_one_chance_to_be_fixed(gold_dir, tmp_path, level):
    bad = say(f"There were 9,999 Bcf [storage_weekly, {NEWEST}].")
    good = say(f"There were {level:,} Bcf [storage_weekly, {NEWEST}].")
    fake = FakeClient(call("query_gold_sql", sql=LEVEL_SQL), bad, good)
    assert ask(fake, gold_dir, tmp_path).status == "answered"
    assert "9,999 is not" in fake.chats[-1][1][-1]["content"]

    fake = FakeClient(call("query_gold_sql", sql=LEVEL_SQL), bad, bad)
    answer = ask(fake, gold_dir, tmp_path / "again")
    assert answer.status == "withheld"
    assert answer.text.startswith("I am not showing this answer")
    assert not (tmp_path / "again" / "cache.jsonl").exists()


def test_an_answer_from_memory_is_not_shown(gold_dir, tmp_path):
    memory = say(f"There were 3,000 Bcf [storage_weekly, {NEWEST}].")
    assert ask(FakeClient(memory, memory), gold_dir, tmp_path).status == "withheld"


def test_refusal(gold_dir, tmp_path):
    fake = FakeClient(say("CANNOT ANSWER: Basis has no oil prices."))
    answer = ask(fake, gold_dir, tmp_path, "What is the oil price?")
    assert (answer.status, answer.citations) == ("refused", [])


def test_the_loop_stops(gold_dir, tmp_path):
    fake = FakeClient(*[call("query_gold_sql", sql=LEVEL_SQL)] * 20)
    assert ask(fake, gold_dir, tmp_path).status == "withheld"
    assert len(fake.chats) == assistant.MAX_STEPS
    assert fake.chats[-1][1][-1]["content"] == assistant.LAST_STEP


def test_the_last_turn_can_still_give_an_answer(gold_dir, tmp_path, level):
    good = say(f"It held {level:,} Bcf [storage_weekly, {NEWEST}].")
    fake = FakeClient(*[call("query_gold_sql", sql=LEVEL_SQL)] * (assistant.MAX_STEPS - 1), good)
    assert ask(fake, gold_dir, tmp_path).status == "answered"


def test_the_log_explains_a_failure(gold_dir, tmp_path):
    bad = say(f"It held 9,999 Bcf [forecasts, {NEWEST}].")
    fake = FakeClient(call("get_forecast", week_ending="2030-01-04"), bad, bad)
    ask(fake, gold_dir, tmp_path)
    steps = json.loads((tmp_path / "requests.jsonl").read_text())["steps"]
    assert steps[0].startswith('get_forecast {"week_ending": "2030-01-04"}: No backtest')
    assert "9,999 is not in the rows" in steps[1]


def test_a_correction_lists_what_can_be_cited(gold_dir, tmp_path, gold):
    change = gold.get_forecast().content["forecast"]["ridge_with_5yr_trailing_normal"]
    text = f"The forecast is {change:.0f} Bcf [{{}}, 2016-07-01]."
    fake = FakeClient(call("get_forecast"), say(text.format("get_forecast")))
    fake.script.append(say(text.format("forecast_next")))
    assert ask(fake, gold_dir, tmp_path).status == "answered"
    assert "[forecast_next, 2016-07-01]" in fake.chats[-1][1][-1]["content"]


@pytest.mark.parametrize(
    "problem",
    [client.LimitReached("The request limit for strong is used up"), client.LlmError("HTTP 503")],
)
def test_the_small_model_takes_over_from_the_strong_one(gold_dir, tmp_path, level, problem):
    good = say(f"It held {level:,} Bcf [storage_weekly, {NEWEST}].")
    fake = FakeClient(problem, call("query_gold_sql", sql=LEVEL_SQL), good)
    answer = ask(fake, gold_dir, tmp_path, "Why is storage at this level?")
    assert (answer.status, answer.route, answer.model) == ("answered", "hard", "small")
    assert "small model took over" in answer.notes[0]
    assert not (tmp_path / "cache.jsonl").exists()  # do not keep the weaker answer


def test_all_rounds_share_one_time_limit(gold_dir, tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(assistant.time, "monotonic", lambda: now[0])
    allowed = []

    class SlowClient(FakeClient):
        def chat(self, model, messages, schemas, usage, seconds):
            allowed.append(seconds)
            now[0] += 25
            if seconds < 25:
                raise client.LlmError(f"{model} took too long")
            return call("query_gold_sql", sql=LEVEL_SQL)

    answer = ask(SlowClient(), gold_dir, tmp_path, "Why is storage at this level?")
    assert allowed == [60, 35, 10] * 2  # the strong model, then the small one
    assert answer.status == "failed"
    assert "strong took too long. Switched to small" in answer.steps


def test_control_c_stops_the_question_and_is_logged(gold_dir, tmp_path):
    fake = FakeClient(call("query_gold_sql", sql=LEVEL_SQL), KeyboardInterrupt())
    assert ask(fake, gold_dir, tmp_path).text == "Stopped."
    assert "query_gold_sql" in (tmp_path / "requests.jsonl").read_text()


def test_a_provider_failure_is_reported(gold_dir, tmp_path):
    answer = ask(FakeClient(client.LlmError("HTTP 400")), gold_dir, tmp_path)
    assert answer.status == "failed"
    assert "HTTP 400" in answer.text


# Cache


def test_a_reworded_question_reuses_the_answer(gold_dir, tmp_path, level):
    good = say(f"There were {level:,} Bcf [storage_weekly, {NEWEST}].")
    first = FakeClient(call("query_gold_sql", sql=LEVEL_SQL), good)
    ask(first, gold_dir, tmp_path)

    vectors = {"What amount of gas is stored?": [0.99, 0.1]}
    second = FakeClient(vectors=vectors)
    answer = ask(second, gold_dir, tmp_path, "What amount of gas is stored?")
    assert answer.cache_hit
    assert answer.status == "answered"
    assert answer.closest_match == pytest.approx(0.995, abs=0.001)
    assert (answer.requests, len(second.chats)) == (1, 0)

    same = FakeClient()
    answer = ask(same, gold_dir, tmp_path, "how much gas is  in storage?")
    assert answer.cache_hit
    assert (answer.requests, answer.paid_plan_cost) == (0, 0.0)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Storage in the East?", "Storage in the Midwest?"),
        ("Highest price in 2022?", "Lowest price in 2022?"),
        ("Highest price in 2022?", "Highest price in 2021?"),
        ("Average price in May 2022?", "Average price in June 2022?"),
        ("How many heating degree days?", "How many cooling degree days?"),
        ("How much gas is in storage?", "How much gas was in storage last year?"),
        ("How much gas is in storage?", "How much gas is in storage in Texas?"),
        ("What is the Henry Hub price?", "What will the Henry Hub price be next month?"),
    ],
)
def test_similar_questions_with_other_facts_are_never_mixed_up(tmp_path, a, b):
    saved = cache.SemanticCache(tmp_path / "cache.jsonl", "v1")
    saved.save(a, [1.0, 0.0], {"text": "answer to a"})
    assert saved.closest(b, [1.0, 0.0]) == (None, None)
    assert saved.closest(a, [1.0, 0.0])[0]


def test_key_facts_ignore_wording():
    assert cache.key_facts("Gas in the Lower 48, at least?") == {"low"}
    assert cache.key_facts("five-year average") == cache.key_facts("5-year average")


def test_new_data_empties_the_cache(gold_dir, tmp_path, level):
    good = say(f"There were {level:,} Bcf [storage_weekly, {NEWEST}].")
    ask(FakeClient(call("query_gold_sql", sql=LEVEL_SQL), good), gold_dir, tmp_path)
    changed = tmp_path / "gold"
    changed.mkdir()
    for file in gold_dir.iterdir():
        (changed / file.name).write_bytes(file.read_bytes())
    prices = pd.read_parquet(changed / "henry_hub_weekly.parquet")
    prices["henry_hub_avg"] += 0.01
    prices.to_parquet(changed / "henry_hub_weekly.parquet", index=False)
    fake = FakeClient(call("query_gold_sql", sql=LEVEL_SQL), good)
    assert not ask(fake, changed, tmp_path).cache_hit


def test_without_embeddings_the_question_is_still_answered(gold_dir, tmp_path, level):
    good = say(f"There were {level:,} Bcf [storage_weekly, {NEWEST}].")
    fake = FakeClient(call("query_gold_sql", sql=LEVEL_SQL), good)
    fake.embed = lambda text, usage: (_ for _ in ()).throw(client.LlmError("down"))
    answer = ask(fake, gold_dir, tmp_path)
    assert answer.status == "answered"
    assert "cache was skipped" in answer.notes[0]


# API client


class Reply:
    def __init__(self, status_code, body, headers=None):
        self.status_code = status_code
        self.text = json.dumps(body)
        self.headers = headers or {}

    def json(self):
        return json.loads(self.text)


class Session:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []
        self.timeouts = []

    def post(self, url, json, headers, timeout):
        self.sent.append((url, json, headers))
        self.timeouts.append(timeout)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


HELLO = Reply(
    200,
    {
        "choices": [{"message": say("hello")}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 5, "total_tokens": 125},
    },
)


def test_chat_counts_hidden_thinking_as_output():
    session, usage = Session(HELLO), client.Usage()
    message = client.LlmClient(SETTINGS, session).chat("small", [], tools.SCHEMAS, usage, 60)
    assert message == say("hello")
    url, body, headers = session.sent[0]
    assert url == "https://llm.test/v1/chat/completions"
    assert headers == {"Authorization": "Bearer secret-key"}
    assert len(body["tools"]) == 3
    assert (usage.input_tokens, usage.output_tokens) == (100, 25)
    assert usage.paid_plan_cost is None  # no price is known for this model


def test_cost_uses_the_listed_prices():
    usage = client.Usage()
    usage.add("gemini-3.5-flash-lite", 1_000_000, 100_000)
    assert usage.paid_plan_cost == pytest.approx(0.30 + 0.25)


def test_a_limit_per_minute_waits_and_a_daily_limit_does_not():
    waits = []
    minute = Reply(429, {"error": {"quotaId": "RequestsPerMinute", "retryDelay": "34s"}})
    session = Session(minute, HELLO)
    api = client.LlmClient(SETTINGS, session, sleep=waits.append)
    assert api.chat("small", [], None, client.Usage(), 60) == say("hello")
    assert waits == [35]

    session = Session(Reply(429, {"error": {"quotaId": "RequestsPerDay", "retryDelay": "34s"}}))
    with pytest.raises(client.LimitReached):
        client.LlmClient(SETTINGS, session, sleep=waits.append).chat("small", [], None, None, 60)
    assert waits == [35]


def test_retries_stay_within_the_time_allowed():
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    def ask_with(session, seconds):
        api = client.LlmClient(SETTINGS, session, sleep=sleep, clock=lambda: now[0])
        return api.chat("strong", [], None, client.Usage(), seconds)

    busy = Reply(503, {"error": {"message": "high demand"}})
    session = Session(busy, HELLO)
    assert ask_with(session, 20) == say("hello")
    assert session.timeouts == [20, 15]

    session = Session(busy, HELLO)
    with pytest.raises(client.LlmError, match="high demand"):
        ask_with(session, 4)  # no time for the 5 second wait
    assert len(session.sent) == 1

    for session, seconds in ((Session(requests.ReadTimeout()), 20), (Session(), 0)):
        with pytest.raises(client.LlmError, match="strong took too long"):
            ask_with(session, seconds)


def test_errors_are_explained_without_the_key():
    session = Session(Reply(400, [{"error": {"code": 400, "message": "bad model"}}]))
    with pytest.raises(client.LlmError, match="^HTTP 400 from small: bad model$") as error:
        client.LlmClient(SETTINGS, session).chat("small", [], None, client.Usage(), 60)
    assert "secret-key" not in str(error.value)
    assert "secret-key" not in repr(SETTINGS)


# Settings and command line


def test_settings(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda path: None)
    for name in ("LLM_API_KEY", *config.LLM_DEFAULTS):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        config.get_llm_settings()
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("SMALL_MODEL", "")
    monkeypatch.setenv("FRONTIER_MODEL", "other")
    settings = config.get_llm_settings()
    assert settings.small_model == config.LLM_DEFAULTS["SMALL_MODEL"]
    assert settings.frontier_model == "other"


def test_command_line(gold_dir, tmp_path, monkeypatch, capsys, level):
    good = say(f"There were {level:,} Bcf [storage_weekly, {NEWEST}].")
    fake = FakeClient(
        call("query_gold_sql", sql=LEVEL_SQL), call("make_chart", kind="storage"), good
    )
    monkeypatch.setattr(config, "get_llm_settings", lambda: SETTINGS)
    monkeypatch.setattr(config, "GOLD_DIR", gold_dir)
    monkeypatch.setattr(config, "AGENT_DIR", tmp_path)
    monkeypatch.setattr(cli, "LlmClient", lambda settings: fake)
    assert cli.main(["How", "much", "gas?"]) == 0
    printed = capsys.readouterr().out
    assert f"{level:,} Bcf" in printed
    assert "SQL:    SELECT period_end" in printed
    assert "Route:  simple" in printed
    assert "Asking small, for up to 60 seconds" in printed
    assert "4 requests" in printed
    assert (tmp_path / "chart.html").is_file()
