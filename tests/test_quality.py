import copy
from datetime import date

import pandas as pd
import pytest

import made_up_bronze as made_up
from basis import config, quality, transforms

TODAY = date(2016, 7, 1)
WEEK = pd.Timestamp("2016-03-04")


@pytest.fixture(scope="module")
def clean():
    raw = made_up.storage(), made_up.henry_hub(), made_up.weather()
    silver = transforms.build_silver(*raw)
    return silver, transforms.build_gold(silver)


def failures(silver, gold, today=TODAY):
    return {r.check.split(" (")[0] for r in quality.run_checks(silver, gold, today) if not r.passed}


def test_clean_data_passes_every_check(clean):
    assert failures(*clean) == set()


def drop(table, where):
    return table[~where].reset_index(drop=True)


def break_missing_week(silver, gold):
    rows = silver["storage"]
    silver["storage"] = drop(rows, rows["period_end"] == WEEK)


def break_missing_weather_day(silver, gold):
    rows = silver["weather"]
    silver["weather"] = drop(rows, (rows["period_end"] == WEEK) & (rows["city"] == "Houston"))


def break_duplicate(silver, gold):
    silver["storage"] = pd.concat([silver["storage"], silver["storage"].tail(1)])


def break_blank_price(silver, gold):
    rows = silver["henry_hub"]
    rows.loc[rows["period_end"] == WEEK, "price_usd_mmbtu"] = None


def break_blank_average(silver, gold):
    rows = gold["storage_weekly"]
    rows.loc[rows["period_end"] == WEEK, "five_year_avg_bcf"] = None


def break_level(silver, gold):
    rows = silver["storage"]
    rows.loc[(rows["period_end"] == WEEK) & (rows["region"] == "East"), "level_bcf"] += 10


def break_price_days(silver, gold):
    rows = gold["henry_hub_weekly"]
    rows.loc[rows["period_end"] == WEEK, "price_days"] = 2


def break_release_date(silver, gold):
    rows = gold["market_weekly"]
    rows.loc[rows["period_end"] == WEEK, "release_date"] = WEEK


@pytest.mark.parametrize(
    ("damage", "expected"),
    [
        (break_missing_week, "No missing weeks"),
        (break_missing_weather_day, "No missing weather days"),
        (break_duplicate, "No duplicate records"),
        (break_blank_price, "No unexpected blanks"),
        (break_blank_average, "No unexpected blanks"),
        (break_level, "Regions add up to the Lower 48"),
        (break_level, "Last week plus net change gives this week"),
        (break_price_days, "At least 3 prices in every week"),
        (break_release_date, "Released after the period ends"),
    ],
)
def test_each_check_fails_on_broken_data(clean, damage, expected):
    silver, gold = copy.deepcopy(clean)
    damage(silver, gold)
    assert expected in failures(silver, gold)


def test_the_known_blank_price_is_allowed(clean, monkeypatch):
    silver, gold = copy.deepcopy(clean)
    break_blank_price(silver, gold)
    monkeypatch.setattr(config, "KNOWN_BLANK_PRICES", ("2016-03-04",))
    assert failures(silver, gold) == set()


def test_data_is_stale_the_day_after_a_report_is_missed(clean):
    # The report for the week ending July 1 came out on Thursday, July 7. That
    # day still counts as on time.
    assert failures(*clean, today=date(2016, 7, 7)) == set()
    assert failures(*clean, today=date(2016, 7, 8)) == {"Data is up to date"}


def storage_checks(name):
    silver = transforms.silver_storage(made_up.storage_from_csv(name))
    return quality.regions_add_up(silver), quality.weeks_roll_forward(silver)


def test_storage_weeks_reconcile():
    for result in storage_checks("storage_weeks.csv"):
        assert result.passed, result.detail


def test_the_broken_storage_file_fails():
    """East is 100 Bcf too high in one week of storage_weeks_broken.csv."""
    level, change = storage_checks("storage_weeks_broken.csv")
    assert not level.passed
    assert level.detail == "2010-01-08: regions differ from the total by +101 Bcf"
    # The error shows up twice: going into the bad week and coming out of it.
    assert not change.passed
    assert "2010-01-08" in change.detail and "2010-01-15" in change.detail
