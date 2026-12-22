from datetime import date

import numpy as np
import pandas as pd
import pytest

import made_up_bronze as made_up
from basis import config, forecast, release_dates

NO_EXCEPTION = [c for c in forecast.FORECASTS if not c.endswith("actual_weather")]


def day(text):
    return pd.Timestamp(text)


@pytest.fixture(scope="module")
def versions():
    return forecast.history(made_up.storage(), made_up.originals({}), made_up.weather())


@pytest.fixture(scope="module")
def results(versions):
    return forecast.walk_forward(*versions, first_week=day("2016-04-01"))


def one_week(storage, weather, week):
    """Run the backtest for a single week, with that week as the newest data."""
    table = forecast.walk_forward(
        storage[storage["period_end"] <= week], weather[weather["period_end"] <= week], week
    )
    assert len(table) == 1
    return table.iloc[0]


# Time honesty


def test_every_forecast_is_made_between_two_reports():
    for week in pd.date_range("2015-11-20", "2027-12-24", freq="7D"):
        made = forecast.forecast_date(week)
        previous, _ = release_dates.storage_release((week - forecast.WEEK).date(), False)
        own, _ = release_dates.storage_release(week.date(), False)
        assert pd.Timestamp(previous) < made < pd.Timestamp(own), week


@pytest.mark.parametrize("week", ["2015-11-20", "2016-01-15", "2016-06-03"])
def test_nothing_released_later_can_change_a_forecast(versions, week):
    """Replace everything not yet public with nonsense. The forecast must not move."""
    storage, weather = (table.copy() for table in versions)
    week = day(week)
    honest = one_week(storage, weather, week)
    late = storage["release_date"] >= honest["forecast_date"]
    storage.loc[late, "level_bcf"] = -99_999.0
    late = weather["release_date"] >= honest["forecast_date"]
    weather.loc[late, ["hdd", "cdd"]] = 99_999.0
    poisoned = one_week(storage, weather, week)
    columns = [*NO_EXCEPTION, "training_weeks", "last_training_week"]
    pd.testing.assert_series_equal(poisoned[columns], honest[columns], check_names=False)
    # The one exception does move, so the nonsense really was in the data.
    assert poisoned["ridge_actual_weather"] != honest["ridge_actual_weather"]


def test_training_stops_two_weeks_before_the_target(results):
    # Last week's storage is out, but its weather is not, so it cannot be used.
    gap = results["period_end"] - results["last_training_week"]
    assert (gap == 2 * forecast.WEEK).all()
    assert (results["real_weather_days"] == 0).all()
    assert results["training_weeks"].is_monotonic_increasing


def test_a_backtest_sees_the_number_known_then_and_not_its_revision():
    series = config.STORAGE_SERIES[0]
    raw = made_up.storage()
    old = (raw["series_id"] == series.series_id) & (raw["period_end"] == "2016-06-03")
    revised = raw[old].assign(value="1", ingested_at=made_up.SECOND_DOWNLOAD)
    storage, _ = forecast.history(
        pd.concat([raw, revised]), made_up.originals({}), made_up.weather()
    )

    def level(when):
        known = forecast.known_before(storage, day(when), ["period_end"])
        return forecast.storage_levels(known)[day("2016-06-03")]

    assert level("2016-07-15") == float(raw.loc[old, "value"].iloc[0])
    assert level("2016-08-02") == 1


def test_originals_are_used_until_the_correction_came_out():
    # January 8, 15 and 29 were corrected. January 22 was not, but it lies
    # between them, so all three count as one correction. It came out with the
    # report for February 5, on February 11. April 1 is a separate one.
    corrected = {"2016-01-08": 11, "2016-01-15": 22, "2016-01-29": 33, "2016-04-01": 44}
    storage, _ = forecast.history(
        made_up.storage(), made_up.originals(corrected), made_up.weather()
    )
    today = forecast.storage_levels(storage.drop_duplicates("period_end", keep="last"))
    plain, _ = forecast.history(made_up.storage(), made_up.originals({}), made_up.weather())
    pd.testing.assert_series_equal(today, forecast.storage_levels(plain))

    def known(when):
        return forecast.storage_levels(forecast.known_before(storage, day(when), ["period_end"]))

    assert known("2016-02-11")[["2016-01-08", "2016-01-15", "2016-01-29"]].tolist() == [11, 22, 33]
    after = known("2016-02-12")
    assert after["2016-01-08"] == today["2016-01-08"]
    assert after["2016-01-29"] == today["2016-01-29"]
    assert known("2016-04-14")["2016-04-01"] == 44
    assert known("2016-04-15")["2016-04-01"] == today["2016-04-01"]

    # The report on January 14 compared 11 with January 1. The one on February
    # 11 already used the corrected level for January 29.
    change = forecast.first_published_change(storage, day("2016-01-08"))
    assert change == 11 - today["2016-01-01"]
    change = forecast.first_published_change(storage, day("2016-02-05"))
    assert change == today["2016-02-05"] - today["2016-01-29"]


# Features and baselines


def test_baselines_match_a_hand_calculation(versions, results):
    levels = forecast.storage_levels(versions[0])
    row = results[results["period_end"] == day("2016-04-01")].iloc[0]
    assert row["persistence"] == levels["2016-03-25"] - levels["2016-03-18"]
    assert row["net_change_bcf"] == levels["2016-04-01"] - levels["2016-03-25"]
    # April 1, 2011 was a Friday, 2012 a Sunday, and so on.
    changes = []
    for year in range(2011, 2016):
        dates = pd.to_datetime([f"{year}-04-01", f"{year}-03-25"])
        end, start = np.interp(dates.asi8, levels.index.as_unit(dates.unit).asi8, levels)
        changes.append(end - start)
    assert row["five_year_avg_change"] == pytest.approx(np.mean(changes))


def test_unknown_days_get_their_trailing_normal():
    daily = pd.DataFrame({"hdd": 10.0, "cdd": 0.0}, index=pd.date_range("2010-01-01", "2016-01-12"))
    daily.loc["2016-01-09":"2016-01-12", "hdd"] = 30.0
    # January 9 to 12 are real. January 13 to 15 are not known yet.
    total, real_days = forecast.week_weather(daily, day("2016-01-15"))
    assert real_days == 4
    assert total["hdd"] == 4 * 30 + 3 * 10


def test_a_day_without_every_city_is_not_used(versions):
    weather = versions[1]
    missing = (weather["city"] == "Houston") & (weather["period_end"] == day("2016-01-05"))
    daily = forecast.daily_degree_days(weather[~missing])
    assert daily.loc["2016-01-05"].isna().all()
    assert daily.loc["2016-01-06"].notna().all()


def test_season_has_no_jump_at_new_year():
    ends = pd.DataFrame(forecast.season(pd.to_datetime(["2015-12-31", "2016-01-01"])))
    assert ends.diff().iloc[1].abs().max() < 0.03


def test_ridge_learns_a_simple_rule():
    """In data where each heating degree day takes 2 Bcf, ridge must find that."""
    rng = np.random.default_rng(0)
    table = pd.DataFrame(rng.normal(size=(300, 6)), columns=forecast.FEATURES)
    ridge = forecast.make_models()["ridge"].fit(table, 5 - 2 * table["hdd"])
    colder = table.iloc[[0]].assign(hdd=table["hdd"][0] + 1)
    assert ridge.predict(colder)[0] - ridge.predict(table.iloc[[0]])[0] == pytest.approx(
        -2, abs=0.05
    )


# The coming week


def test_next_week_uses_the_real_days_that_are_out(versions):
    storage, weather = versions
    # On June 17, 2016 the newest report is for June 10. Weather is out to the 10th.
    row = forecast.next_week(storage, weather, date(2016, 6, 17)).iloc[0]
    assert row["period_end"] == day("2016-06-17")
    assert row["real_weather_days"] == 0
    row = forecast.next_week(storage, weather, date(2016, 6, 21)).iloc[0]
    assert row["period_end"] == day("2016-06-17")
    assert row["real_weather_days"] == 4


# Scores


def test_scores_match_a_hand_calculation():
    results = pd.DataFrame(
        {
            "period_end": pd.to_datetime(["2020-01-03", "2020-03-27", "2020-07-03", "2021-07-02"]),
            "net_change_bcf": [-100.0, -20.0, 50.0, 60.0],
        }
    ).assign(**{column: 0.0 for column in forecast.FORECASTS})
    scores = forecast.scorecard(results)
    row = scores[scores["forecast"] == forecast.FORECASTS["persistence"]].set_index("period")
    assert row["weeks"].tolist() == [4, 2, 2]
    assert row["mae"].tolist() == [57.5, 60, 55]
    assert row["rmse"]["Heating season (Nov-Mar)"] == pytest.approx(np.sqrt((100**2 + 20**2) / 2))
    assert forecast.mae_by_year(results)["ridge_normal_weather"].to_dict() == {
        2020: pytest.approx(170 / 3),
        2021: 60,
    }


def test_all_forecasts_are_scored_on_the_same_weeks(results):
    assert results[list(forecast.FORECASTS)].notna().all().all()


def test_without_data_the_command_says_what_to_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "BRONZE_DIR", tmp_path)
    assert forecast.main() == 1
    assert "python -m basis.ingest_eia" in capsys.readouterr().err
