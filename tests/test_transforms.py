from datetime import date

import pandas as pd
import pytest

import made_up_bronze as made_up
from basis import config, transforms


def day(text):
    return pd.Timestamp(text)


def one(table, period_end, **where):
    rows = table[table["period_end"] == day(period_end)]
    for column, value in where.items():
        rows = rows[rows[column] == value]
    assert len(rows) == 1
    return rows.iloc[0]


@pytest.fixture(scope="module")
def bronze():
    return made_up.storage(), made_up.henry_hub(), made_up.weather()


@pytest.fixture(scope="module")
def gold(bronze):
    return transforms.build_gold(transforms.build_silver(*bronze))


def test_market_holidays():
    holidays = {d.date() for d in transforms.market_holidays()}
    # Good Friday, Juneteenth once it was a holiday, and July 4 on a Saturday.
    assert {date(2026, 4, 3), date(2024, 6, 19), date(2026, 7, 3)} <= holidays
    # Columbus Day, Juneteenth 2021, and the Friday before a Saturday January 1.
    assert not {date(2026, 10, 12), date(2021, 6, 18), date(2021, 12, 31)} & holidays


# Silver


def test_a_revision_replaces_the_value_and_moves_the_release_date():
    series = config.STORAGE_SERIES[0]
    friday = day("2016-06-24")
    first = made_up.storage_row(series, friday, 100)
    second = made_up.storage_row(series, friday, 90, made_up.SECOND_DOWNLOAD)
    silver = transforms.silver_storage(pd.DataFrame([second, first]))
    assert len(silver) == 1
    assert silver["level_bcf"][0] == 90
    assert silver["revised"][0]
    # 90 was not public on June 30, 2016. We first saw it on August 1.
    assert silver["release_date"][0] == day("2016-08-01")


def test_a_change_that_is_not_to_the_value_is_not_a_revision():
    series = config.STORAGE_SERIES[0]
    first = made_up.storage_row(series, day("2016-06-24"), 100)
    second = {**first, "source_route": "renamed", "ingested_at": made_up.SECOND_DOWNLOAD}
    silver = transforms.silver_storage(pd.DataFrame([first, second]))
    assert not silver["revised"][0]
    assert silver["release_date"][0] == day("2016-06-30")


# Gold


def test_averages_match_the_report_eia_published():
    """Real levels in, and the numbers in EIA's report for March 20, 2026 out."""
    silver = transforms.silver_storage(made_up.storage_from_csv("eia_storage_march.csv"))
    gold = transforms.gold_storage(silver)
    published = {  # net change, year ago, five-year average
        "East": (-31, 298, 323),
        "Midwest": (-23, 367, 415),
        "South Central": (-2, 720, 787),
        "Pacific": (-1, 192, 167),
        "Lower 48": (-54, 1739, 1815),
    }
    columns = ["net_change_bcf", "year_ago_bcf", "five_year_avg_bcf"]
    for region, numbers in published.items():
        row = one(gold, "2026-03-20", region=region)
        assert tuple(round(row[column]) for column in columns) == numbers


def test_december_11_gap_to_eia_comes_from_a_revision():
    """EIA published 6.2% above average. Today's data gives 6.3%.

    EIA lowered December 5 and 12, 2025 after first publishing them. With the
    first published levels, we get the report's numbers exactly.
    """
    raw = made_up.storage_from_csv("eia_storage_december.csv")
    columns = ["year_ago_bcf", "five_year_avg_bcf", "surplus_bcf"]

    def lower_48(rows):
        gold = transforms.gold_storage(transforms.silver_storage(rows))
        row = one(gold, "2026-12-11", region="Lower 48")
        return [round(row[column]) for column in columns], round(row["surplus_pct"], 1)

    assert lower_48(raw) == ([3593, 3535, 221], 6.3)
    first_published = {"2025-12-05": "3746", "2025-12-12": "3579"}
    total = raw["series_id"] == config.STORAGE_SERIES[0].series_id
    for period_end, level in first_published.items():
        raw.loc[total & (raw["period_end"] == period_end), "value"] = level
    assert lower_48(raw) == ([3603, 3537, 219], 6.2)


def test_a_missing_week_leaves_blanks_instead_of_guesses():
    raw = made_up.storage()
    gap = raw[raw["period_end"] != "2015-01-09"]
    gold = transforms.gold_storage(transforms.silver_storage(gap))
    assert pd.isna(one(gold, "2015-01-16", region="East")["net_change_bcf"])
    # January 8, 2015 falls inside the hole, so there is no year-ago level.
    row = one(gold, "2016-01-08", region="East")
    assert pd.isna(row["year_ago_bcf"])
    assert pd.isna(row["five_year_avg_bcf"])


def test_weekly_price_uses_trading_days_only():
    raw = made_up.henry_hub()
    raw = raw[raw["period_end"].between("2016-05-28", "2016-06-08")].reset_index(drop=True)
    raw["value"] = ["9", "1", "2", None, "3", "5", "5", "5"]
    gold = transforms.gold_henry_hub(transforms.silver_henry_hub(raw))
    # Monday the 30th is Memorial Day, so its 9 is dropped. Thursday is blank.
    # The next week has no Friday yet, so it is left out.
    assert gold["period_end"].tolist() == [day("2016-06-03")]
    assert gold["henry_hub_avg"].tolist() == [2.0]
    assert gold["price_days"].tolist() == [3]


def test_weekly_degree_days_are_a_weighted_seven_day_total():
    raw = made_up.weather()
    raw = raw[raw["period_end"] <= "2010-01-09"].assign(hdd=0.0, cdd=0.0)
    in_week = raw["period_end"].between("2010-01-02", "2010-01-08")
    raw.loc[in_week & (raw["city"] == "Chicago"), "hdd"] = 10.0
    raw.loc[~in_week, "hdd"] = 1000.0
    gold = transforms.gold_degree_days(transforms.silver_weather(raw))
    # The week ending January 1 has only one day of weather, so it has no row.
    assert gold["period_end"].tolist() == [day("2010-01-08")]
    assert gold["hdd"][0] == pytest.approx(7 * 10 * config.city_weights()["Chicago"])


def test_trailing_normal_is_the_average_of_the_five_years_before(gold):
    raw = transforms.silver_weather(made_up.weather())
    daily = (raw["hdd"] * raw["weight"]).groupby(raw["period_end"]).sum()
    totals = []
    for year in range(2011, 2016):
        end = pd.Timestamp(year, 3, 4)
        totals.append(daily[end - pd.Timedelta(days=6) : end].sum())
    row = one(gold["degree_days_weekly"], "2016-03-04")
    assert row["hdd_5yr_trailing_normal"] == pytest.approx(sum(totals) / 5)
    assert row["hdd_anomaly"] == pytest.approx(row["hdd"] - sum(totals) / 5)


def test_a_joined_week_waits_for_its_slowest_input(gold):
    # Storage came out on Thursday the 9th. The weather was ready on Friday.
    row = one(gold["market_weekly"], "2016-06-03", region="East")
    assert row["release_date"] == day("2016-06-10")
    assert one(gold["storage_weekly"], "2016-06-03", region="East")["release_date"] == day(
        "2016-06-09"
    )


@pytest.mark.parametrize("cutoff", ["2015-11-20", "2016-01-15", "2016-06-09"])
def test_no_row_contains_a_number_from_after_its_release_date(bronze, cutoff):
    """Rebuild gold from only what was public on a date. Nothing may change.

    One old week is revised in August 2016. The change, year-ago and average
    columns that use that week must not claim to be from before August.
    """
    raw = dict(zip(["storage", "henry_hub", "weather"], bronze, strict=True))
    old_week = raw["storage"]["period_end"] == "2015-06-05"
    revised = raw["storage"][old_week].assign(value="1", ingested_at=made_up.SECOND_DOWNLOAD)
    today = transforms.build_gold(
        transforms.build_silver(
            pd.concat([raw["storage"], revised]), raw["henry_hub"], raw["weather"]
        )
    )
    public = [table[table["release_date"] <= cutoff] for table in raw.values()]
    back_then = transforms.build_gold(transforms.build_silver(*public))
    for name, table in today.items():
        keys = [c for c in ("region", "period_end") if c in table]
        expected = table[table["release_date"] <= day(cutoff)].reset_index(drop=True)
        actual = expected[keys].merge(back_then[name], how="left", on=keys)
        assert len(expected) > 0
        pd.testing.assert_frame_equal(actual, expected)
