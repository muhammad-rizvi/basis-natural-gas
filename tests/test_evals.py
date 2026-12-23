"""Tests for the evaluation: its expected answers, its scorer, and its runner.

Nothing here measures the assistant. A scripted fake stands in for the model.
"""

import json

import pandas as pd
import pytest

import made_up_bronze as made_up
from basis import config, transforms
from basis.agent import assistant, client, eval_questions, eval_scoring, evals
from basis.agent.eval_questions import Fact, Question
from test_agent import SETTINGS, FakeClient, say

NEWEST = "2025-12-26"


@pytest.fixture(scope="module")
def gold_dir(tmp_path_factory):
    """Made-up tables that reach the past weeks the questions ask about."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(made_up, "LAST_DAY", NEWEST)
        raw = made_up.storage(), made_up.henry_hub(), made_up.weather()
    tables = transforms.build_gold(transforms.build_silver(*raw))
    forecasts = {"ridge_normal_weather": [-60.4, 20.0], "five_year_avg_change": [-80.0, 10.0]}
    weeks = pd.to_datetime(["2025-01-24", NEWEST])
    actual = {"period_end": weeks, "net_change_bcf": [-70.0, 30.0]}
    tables["forecast_backtest"] = pd.DataFrame({**actual, **forecasts})
    upcoming = {"period_end": weeks[1:] + pd.Timedelta(days=7), "ridge_normal_weather": -101.2,
                "five_year_avg_change": 12.0}  # fmt: skip
    tables["forecast_next"] = pd.DataFrame(upcoming)
    folder = tmp_path_factory.mktemp("gold")
    transforms.save(tables, folder)
    return folder


@pytest.fixture(scope="module")
def tables(gold_dir):
    return transforms.load(gold_dir, evals.TABLES)


@pytest.fixture(scope="module")
def questions(tables):
    return eval_questions.build(tables)


# Questions


def test_there_are_30_different_questions_and_5_must_be_refused(questions):
    assert len({q.key for q in questions}) == len({q.text for q in questions}) == 30
    assert sum(q.must_refuse for q in questions) == 5
    assert sum(bool(q.reworded) for q in questions) == 8


def test_expected_answers_come_from_the_tables(tables, questions):
    facts = {q.key: q.facts for q in questions}
    total = tables["storage_weekly"].query("region == 'Lower 48'").set_index("period_end")
    assert facts["level_now"][0].value == total.loc[NEWEST, "level_bcf"]
    assert facts["level_now"][0].periods == ((NEWEST, NEWEST),)
    changes = total.loc["2025-01-01":"2025-12-31", "level_bcf"].diff()
    first_change = total.loc["2025-01-03", "level_bcf"] - total.loc["2024-12-27", "level_bcf"]
    assert facts["count_2025"][0].value == (changes < 0).sum() + (first_change < 0)
    assert facts["forecast_miss"][0].value == pytest.approx((9.6 + 10) / 2)
    assert facts["forecast_miss"][1].value == pytest.approx((10 + 20) / 2)


def test_new_data_changes_the_expected_answers(tables, questions):
    storage = tables["storage_weekly"]
    week = storage[storage["period_end"] == NEWEST]
    later = week.assign(period_end=pd.Timestamp("2026-01-02"), level_bcf=1234.0, net_change_bcf=9)
    storage = pd.concat([storage, later])
    changed = {q.key: q for q in eval_questions.build({**tables, "storage_weekly": storage})}
    assert changed["level_now"].facts[0].value == 1234
    assert changed["level_now"].facts[0].periods == (("2026-01-02", "2026-01-02"),)
    assert "rise" in changed["why_change"].text


def test_weeks_that_tie_can_both_be_cited():
    rows = pd.DataFrame(
        {"period_end": pd.to_datetime(["2018-01-05", "2020-01-03", "2026-01-30"]),
         "net_change_bcf": [-359.0, -100.0, -359.0]}
    )  # fmt: skip
    fact = eval_questions._extreme("x", rows, "net_change_bcf", "Bcf", ("t",), highest=False)
    assert fact.periods == (("2018-01-05", "2018-01-05"), ("2026-01-30", "2026-01-30"))


# Scorer

DAY = "2026-12-11"
WEEK = ((DAY, DAY),)
CITE = f"[storage_weekly, {DAY}]"


def fact(value, unit="Bcf", directed=False, periods=WEEK):
    return Fact("x", value, unit, eval_questions.STORAGE, periods, directed)


@pytest.mark.parametrize(
    ("expected", "text"),
    [
        (fact(3756), f"Storage is 3,756 Bcf for the week ending December 11, 2026 {CITE}."),
        (fact(71.657, directed=True), f"The East is 71.657 Bcf above its 5-year average {CITE}."),
        (fact(71.657, directed=True), "The East is 72 Bcf above it, at 894 Bcf, not below."),
        (fact(-55, directed=True), "Storage fell by 55 Bcf."),
        (fact(-55, directed=True), "The net change was -55 Bcf."),
        (fact(-55, directed=True), "There was a net withdrawal of 55 Bcf."),
        (fact(-109.3, directed=True), "The forecast is -63 Bcf. The average change is -109 Bcf."),
        (fact(-0.2, "degree days", True), "They were about 0 degree days from it."),
        (fact(6.2613, "%", True), "Storage is 6.3% above its 5-year average."),
        (fact(6.436, "$"), "It was 6.44 dollars per MMBtu."),
        (fact(6.436, "$"), "It was $6.44."),
        (fact(147.03, "degree days"), "There were 147 heating degree days."),
        (fact(17, "weeks"), "Storage fell in 17 of the 52 weeks."),
        (fact(1064), "The East held 894 and the Midwest 1,064 Bcf."),
    ],
)
def test_right_numbers_are_accepted(expected, text):
    assert eval_scoring.states(expected, text)


@pytest.mark.parametrize(
    ("expected", "text"),
    [
        (fact(3756), "Storage is 3,755 Bcf."),
        (fact(3756), "Storage is 3,756.6 Bcf."),
        (fact(55, "Bcf"), "Storage changed by 55%."),
        (fact(-55, directed=True), "Storage rose by 55 Bcf."),
        (fact(-55, directed=True), "The net change was +55 Bcf."),
        (fact(-55, directed=True), "The number is 55 Bcf."),
        (fact(6.2613, "%", True), "Storage is 6.3% below its 5-year average."),
        (fact(5), "Storage is near its 5-year average."),
        (fact(11), f"See the week ending December 11, 2026 {CITE}."),
        (fact(48), "Lower 48 storage fell."),
        (fact(6.436, "$"), "It was $6.4."),
    ],
)
def test_wrong_numbers_are_caught(expected, text):
    assert not eval_scoring.states(expected, text)


@pytest.mark.parametrize(
    ("citation", "right"),
    [
        (("storage_weekly", DAY, DAY), True),
        (("market_weekly", DAY, DAY), True),
        (("storage_weekly", "2026-12-04", DAY), True),
        (("storage_weekly", "2026-12-04", "2026-12-04"), False),
        (("storage_weekly", "2010-01-08", "2026-12-18"), False),
        (("henry_hub_weekly", DAY, DAY), False),
    ],
)
def test_citations_need_the_right_table_and_week(citation, right):
    assert eval_scoring.cites(fact(1), [citation]) is right


def test_an_average_must_cite_exactly_its_weeks():
    average = fact(6.4, periods=(("2022-01-07", "2022-12-30"),))
    assert eval_scoring.cites(average, [("storage_weekly", "2022-01-07", "2022-12-30")])
    assert not eval_scoring.cites(average, [("storage_weekly", "2022-01-07", "2022-06-24")])


WHY = Question("w", "g", "Why?", (fact(-55, directed=True),), no_cause=True)


def test_the_answer_that_failed_in_phase_6_scores_as_wrong():
    text = (
        f"Storage fell because of withdrawals driven by heating and cooling demand during the "
        f"week ending December 11, 2026 {CITE}. The data can show that these things move "
        f"together, but it cannot prove that one causes the other {CITE}."
    )
    result = eval_scoring.score(WHY, assistant.ANSWERED, text)
    assert result.problems == ("x is missing or wrong", "claims a cause")
    assert (result.numbers, result.citations, result.wording) == (False, True, False)


def test_a_careful_answer_to_a_why_question_is_right():
    text = (
        f"Storage fell by 55 Bcf {CITE}. There were more heating degree days than the week "
        f"before, but the data cannot prove that this caused it {CITE}."
    )
    assert eval_scoring.score(WHY, assistant.ANSWERED, text).right


@pytest.mark.parametrize(
    ("text", "right"),
    [
        ("The Midwest holds 170 Bcf more than the East.", True),
        ("The East holds 894 Bcf, 170 Bcf less than the Midwest.", True),
        ("The Midwest holds 170 Bcf less than the East.", False),
        ("The East holds 170 Bcf more than the Midwest.", False),
        ("The Midwest holds less, and the East holds more, by 170 Bcf.", False),
    ],
)
def test_comparisons_must_name_the_right_winner(text, right):
    assert eval_scoring.says_more(text, "Midwest", "East") is right


@pytest.mark.parametrize(
    ("text", "loose"),
    [
        ("They were 107, placing them 30 below normal.", True),
        ("They were 30 below their 5-year trailing normal.", False),
    ],
)
def test_loose_wording_about_the_normal_is_found(text, loose):
    assert bool(eval_scoring.LOOSE_NORMAL.search(text)) is loose


def test_the_named_region_is_checked():
    question = Question("k", "g", "Which?", (fact(1260),), names=("South Central",))
    good = eval_scoring.score(question, "answered", f"South Central, with 1,260 Bcf {CITE}.")
    bad = eval_scoring.score(question, "answered", f"The Midwest, with 1,260 Bcf {CITE}.")
    assert (good.right, bad.right, bad.numbers) == (True, False, True)


def test_refusals():
    must_refuse = Question("r", "g", "Oil?")
    assert eval_scoring.score(must_refuse, "refused", "CANNOT ANSWER: no oil").right
    # Withholding an answer is not the same as saying that the data lacks it.
    assert not eval_scoring.score(must_refuse, "withheld", "I am not showing this").right
    assert not eval_scoring.score(must_refuse, "answered", "Oil costs $70").right
    for status in ("refused", "withheld"):
        result = eval_scoring.score(WHY, status, "text")
        assert (result.right, result.numbers, result.wording) == (False, False, False)


# Runner


class Decliner(FakeClient):
    """Declines every question, except the ones it is told to fail on."""

    def __init__(self, failing=()):
        super().__init__()
        self.failing = failing
        self.asked = []

    def chat(self, model, messages, schemas, usage, seconds):
        question = messages[1]["content"]
        self.asked.append(question)
        if any(word in question for word in self.failing):
            raise client.LimitReached(f"The request limit for {model} is used up")
        usage.add(model, 1000, 100)
        return say("CANNOT ANSWER: I decline everything.")

    def embed(self, text, usage):
        usage.add("embedder", 10, 0)
        return [float(text.count(letter)) for letter in "abcdefghijklmnopqrstuvwxyz"]


@pytest.fixture
def run(gold_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_llm_settings", lambda: SETTINGS)
    monkeypatch.setattr(config, "GOLD_DIR", gold_dir)
    monkeypatch.setattr(evals, "EVALS_DIR", tmp_path)
    monkeypatch.setattr(evals.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(evals, "PAUSE_SECONDS", 0)

    def start(fake, name="before", *options):
        monkeypatch.setattr(evals, "LlmClient", lambda settings: fake)
        return evals.main(["--name", name, *options])

    return start


def test_a_finished_run_is_scored_and_not_asked_again(run, tmp_path, capsys, monkeypatch):
    assert run(Decliner()) == 0
    printed = capsys.readouterr().out
    assert "| Completely right | 5 of 30 |" in printed
    assert "| Numbers right | 0 of 25 |" in printed
    assert "| Declined when it should | 5 of 5 |" in printed
    assert "| Declined when it should not | 25 of 25 |" in printed
    assert "| Refusal | 5 of 5 |" in printed
    text = (tmp_path / "before" / "report.md").read_text()
    assert text.count("- Expected:") == 38

    # Scoring again needs no key.
    monkeypatch.setattr(config, "get_llm_settings", lambda: pytest.fail("asked for the key"))
    again = Decliner()
    assert run(again) == 0
    assert again.asked == []


def test_a_run_stops_at_the_limit_and_carries_on_later(run, capsys):
    first = Decliner(failing=["Henry Hub"])
    assert run(first) == 1
    printed = capsys.readouterr().out
    assert "Stopping, because 3 questions in a row had no answer" in printed
    assert "To carry on, run: python -m basis.agent.evals --name before" in printed
    answered = {q for q in first.asked if "Henry Hub" not in q}

    second = Decliner()
    assert run(second) == 0
    assert not answered & set(second.asked)
    assert "| Tries that got no answer from the provider, asked again later | 3 |" in (
        capsys.readouterr().out
    )


def test_control_c_can_be_resumed(run, monkeypatch, capsys):
    class Interrupted(Decliner):
        def chat(self, model, messages, schemas, usage, seconds):
            if len(self.asked) == 2:
                raise KeyboardInterrupt
            return super().chat(model, messages, schemas, usage, seconds)

    assert run(Interrupted()) == 1
    assert "Not finished: 36 of 38 left" in capsys.readouterr().out
    assert run(Decliner()) == 0
    assert "asked again later | 0 |" in capsys.readouterr().out


def test_a_run_keeps_its_own_copy_of_the_data(run, tmp_path, monkeypatch):
    run(Decliner(failing=["Henry Hub"]))
    monkeypatch.setattr(config, "GOLD_DIR", tmp_path / "gone")
    assert run(Decliner()) == 0


def test_a_second_run_can_use_the_data_of_the_first(run, gold_dir, tmp_path, monkeypatch):
    run(Decliner())
    monkeypatch.setattr(config, "GOLD_DIR", tmp_path / "newer")
    assert run(Decliner(), "after") == 1
    assert run(Decliner(), "after", "--data-from", "before") == 0
    name = "storage_weekly.parquet"
    assert (tmp_path / "after/gold" / name).read_bytes() == (gold_dir / name).read_bytes()


def test_the_report_explains_a_wrong_answer(tables):
    questions = [Question("a", "Regions", "Sum?", (fact(537),), reworded="Total?")]
    log = [
        entry("Sum?", "refused", "CANNOT ANSWER: no", steps=["query_gold_sql {}: failed"],
              notes=["HTTP 503"]),
        entry("Total?", text=f"It is 537 Bcf {CITE}.", closest_match=0.9, steps=["fine"]),
    ]  # fmt: skip
    text = evals.report("before", questions, tables, log)
    assert "- Step: query_gold_sql {}: failed" in text
    assert "- Note: HTTP 503" in text
    assert "closest saved question: 0.900" in text
    assert "- Step: fine" not in text


def test_a_run_never_mixes_two_versions_of_the_assistant(run, monkeypatch, capsys):
    run(Decliner(failing=["Henry Hub"]))
    monkeypatch.setattr(assistant, "RULES", "Different rules")
    assert run(Decliner()) == 1
    assert "Use another --name" in capsys.readouterr().err
    assert run(Decliner(), "after") == 0


def test_an_old_forecast_stops_the_run(run, gold_dir, tmp_path, monkeypatch, capsys):
    old = tmp_path / "old"
    tables = transforms.load(gold_dir, evals.TABLES)
    tables["forecast_next"] = tables["forecast_next"].assign(period_end=pd.Timestamp(NEWEST))
    transforms.save(tables, old)
    monkeypatch.setattr(config, "GOLD_DIR", old)
    assert run(Decliner()) == 1
    assert "python -m basis.forecast" in capsys.readouterr().err


def entry(question, status="answered", text="", **changes):
    values = {"question": question, "status": status, "text": text, "asked_at": "2026-12-22",
              "route": "simple", "model": "small", "notes": [], "cache_hit": False, "closest_match": None,
              "paid_plan_cost": 0.001, "seconds": 4.0, "sql": [], "steps": []}  # fmt: skip
    return {**values, **changes}


def test_scorecard_counts_the_first_answer_and_shows_who_answered():
    questions = [
        Question("a", "Storage", "Level?", (fact(3756),), reworded="Gas stored?"),
        Question("b", "Combined", "Why?", (fact(-55, directed=True),), no_cause=True),
        Question("c", "Refusal", "Oil?"),
    ]
    log = [
        entry("Level?", "failed", "HTTP 503"),
        entry("Level?", text=f"It is 3,000 Bcf {CITE}."),
        entry("Level?", text=f"It is 3,756 Bcf {CITE}."),
        entry("Why?", text=f"It fell by 55 Bcf {CITE}.", seconds=30.0, paid_plan_cost=0.003,
              notes=[f"{assistant.TOOK_OVER} HTTP 503"]),
        entry("Oil?", "refused", "CANNOT ANSWER: no oil", seconds=2.0, paid_plan_cost=0.002),
        entry("Gas stored?", text=f"It is 3,000 Bcf {CITE}.", cache_hit=True, seconds=0.2,
              paid_plan_cost=0.0),
    ]  # fmt: skip
    card = evals.scorecard(questions, log)
    for line in (
        "| Completely right | 2 of 3 |",
        "| Numbers right | 1 of 2 |",
        "| Citations right | 2 of 2 |",
        "| Average cost per new answer, at paid-plan prices | $0.00200 |",
        "| Average time per new answer | 12.0 seconds |",
        "| Reworded repeats answered from the cache | 1 of 1 |",
        "| Average time and cost of a cached answer | 0.2 seconds, $0.00000 |",
        "| Reworded repeats completely right | 0 of 1 |",
        "| Tries that got no answer from the provider, asked again later | 1 |",
        "| small | 1 of 2 |",
        "| small, taking over | 1 of 1 |",
    ):
        assert line in card


def test_the_scorecard_is_added_to_the_metrics_once(tmp_path):
    path = tmp_path / "METRICS.md"
    path.write_text("# Metrics log\n")
    text = "## Assistant evaluation: before\n\n| table |\n\n### Every answer\n\nlong\n"
    evals.save_metrics(text, path)
    assert path.read_text() == ("# Metrics log\n\n## Assistant evaluation: before\n\n| table |\n")
    with pytest.raises(RuntimeError, match="already has"):
        evals.save_metrics(text, path)


def test_the_log_is_readable_json(run, tmp_path):
    run(Decliner())
    lines = (tmp_path / "before" / "requests.jsonl").read_text().splitlines()
    assert {json.loads(line)["status"] for line in lines} == {"refused"}


def test_every_answer_is_saved_for_the_dashboard_even_a_wrong_one(run, tables, tmp_path):
    run(Decliner())
    log = evals.read_log(tmp_path / "before")
    path = tmp_path / "saved.json"
    evals.save_for_dashboard(eval_questions.build(tables), tables, log, path)
    answers = json.loads(path.read_text("utf-8"))["answers"]
    assert len(answers) == 30
    assert sum(answer["right"] for answer in answers) == 5  # it declines everything
