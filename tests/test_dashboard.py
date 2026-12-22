from datetime import date

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import made_up_bronze as made_up
from basis import charts, config, forecast, transforms

APP = str(config.PROJECT_ROOT / "dashboard" / "app.py")
NEWEST = pd.Timestamp(made_up.LAST_DAY)


@pytest.fixture(scope="module")
def gold():
    silver = transforms.build_silver(made_up.storage(), made_up.henry_hub(), made_up.weather())
    return transforms.build_gold(silver)


def open_app(gold, folder, monkeypatch):
    transforms.save(gold, folder)
    monkeypatch.setattr(config, "GOLD_DIR", folder)
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    return app


def cards(app):
    return {card.label: card.value for card in app.metric}


# Numbers


def test_a_missing_price_is_not_replaced_by_an_older_one(gold):
    prices = gold["henry_hub_weekly"]
    assert charts.price_for_week(prices, NEWEST)["period_end"] == NEWEST
    assert charts.price_for_week(prices[prices["period_end"] < NEWEST], NEWEST) is None


def test_the_data_is_behind_only_after_the_next_report_is_out():
    # EIA's schedule moves the December 18, 2026 week to Wednesday the 23rd.
    week = pd.Timestamp("2026-12-11")
    assert charts.storage_report_dates(week) == (date(2026, 12, 17), date(2026, 12, 23))
    assert not charts.is_behind(week, date(2026, 12, 23))
    assert charts.is_behind(week, date(2026, 12, 24))


def test_price_dots_are_lower_48_weeks_with_a_five_year_average(gold):
    rows = charts.price_against_surplus(gold["market_weekly"])
    assert set(rows["region"]) == {"Lower 48"}
    assert rows["period_end"].min() == pd.Timestamp("2015-01-02")
    assert rows.loc[rows["when"] == "Newest week", "period_end"].tolist() == [NEWEST]
    assert (rows["when"] == "Past 52 weeks").sum() == 51


def test_every_chart_axis_names_its_unit(gold):
    market = charts.region_history(gold["market_weekly"], "Lower 48", 52)
    storage = charts.region_history(gold["storage_weekly"], "East", 52)
    assert len(storage) == 52
    assert "Gas in storage (Bcf)" in charts.storage_chart(storage).to_json()
    assert "Bcf (bars)  |  degree days, °F (lines)" in charts.weather_chart(market).to_json(
        ensure_ascii=False
    )
    price = charts.price_chart(charts.price_against_surplus(gold["market_weekly"])).to_json()
    assert "5-year average (Bcf)" in price
    assert "($/MMBtu)" in price


# The app


def test_cards_match_the_gold_tables(gold, tmp_path, monkeypatch):
    app = open_app(gold, tmp_path, monkeypatch)
    storage, prices = gold["storage_weekly"], gold["henry_hub_weekly"]
    row = storage[(storage["region"] == "Lower 48") & (storage["period_end"] == NEWEST)].iloc[0]
    price = prices.loc[prices["period_end"] == NEWEST, "henry_hub_avg"].iloc[0]
    assert cards(app) == {
        "Gas in storage": f"{row['level_bcf']:,.0f} Bcf",
        "Against the 5-year average": f"{row['surplus_pct']:+.1f}%",
        "Net change in the week": f"{row['net_change_bcf']:+,.0f} Bcf",
        "Henry Hub average price": f"${price:.2f}/MMBtu",
    }
    assert "newer storage report" in app.warning[0].value  # the made-up data ends in 2016


def test_the_newest_storage_week_shows_before_its_price_and_weather(gold, tmp_path, monkeypatch):
    late = {name: t[t["period_end"] < NEWEST] for name, t in gold.items()}
    app = open_app({**late, "storage_weekly": gold["storage_weekly"]}, tmp_path, monkeypatch)
    assert app.subheader[0].value == "Lower 48 states, week ending June 24, 2016"
    assert cards(app)["Henry Hub average price"] == "Not out yet"
    assert any("week ending June 17, 2016" in text.value for text in app.markdown)


def test_region_selector_starts_at_south_central(gold, tmp_path, monkeypatch):
    app = open_app(gold, tmp_path, monkeypatch)
    assert app.selectbox[0].value == "South Central"
    app.selectbox[0].select("Pacific").run()
    assert not app.exception
    assert any(title.value.startswith("Pacific:") for title in app.subheader)


def test_without_tables_the_app_says_what_to_run(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GOLD_DIR", tmp_path)
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    assert "python -m basis.transforms" in app.error[0].value


def test_forecast_tab(gold, tmp_path, monkeypatch):
    app = open_app(gold, tmp_path, monkeypatch)
    assert "python -m basis.forecast" in app.info[0].value

    history = forecast.history(made_up.storage(), made_up.originals({}), made_up.weather())
    results = forecast.walk_forward(*history, first_week=pd.Timestamp("2016-04-01"))
    upcoming = forecast.next_week(*history, date(2016, 7, 1))
    app = open_app(
        {**gold, "forecast_backtest": results, "forecast_next": upcoming}, tmp_path, monkeypatch
    )
    assert not app.info
    assert cards(app)["Ridge forecast"] == f"{upcoming['ridge_normal_weather'][0]:+,.0f} Bcf"
    assert any("week ending July 1, 2016" in title.value for title in app.subheader)
    chart = charts.forecast_chart(results).to_json()
    assert "Net change in storage (Bcf)" in chart
