"""Phase 2: turn raw bronze rows into clean silver tables and weekly gold tables.

Run with: python -m basis.transforms

Silver has one typed row per record. Gold has one row per week, where a week
runs from Saturday to Friday to match EIA's storage report.

Every gold row's release_date is the latest release date among its inputs. A
backtest can then keep the rows released before its forecast date and be sure
that no later number is hidden inside an average.

notebooks/databricks_pipeline.py does the same work in PySpark.
"""

import sys

import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar,
    GoodFriday,
    Holiday,
    USLaborDay,
    USMartinLutherKingJr,
    USMemorialDay,
    USPresidentsDay,
    USThanksgivingDay,
    nearest_workday,
    sunday_to_monday,
)

from basis import bronze, config

FRIDAY = 4
DAY = pd.Timedelta(days=1)


class MarketHolidays(AbstractHolidayCalendar):
    """Days when U.S. gas trading is closed. A Saturday New Year's Day is not moved."""

    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas Day", month=12, day=25, observance=nearest_workday),
    ]


def market_holidays():
    """Return the market holidays as a list of dates."""
    return list(MarketHolidays().holidays(config.START_DATE, "2035-12-31"))


# Silver


def dated_versions(rows, keys, values):
    """Return every version of each record, oldest first, with honest release dates.

    A revised number was not public on the original release date. All we know is
    that it was public by the time we downloaded it, so a revised record gets
    the later of the two dates.
    """
    rows = rows.sort_values([*keys, "ingested_at"], kind="stable").reset_index(drop=True)
    for column in ("period_end", "release_date"):
        rows[column] = pd.to_datetime(rows[column]).astype("datetime64[us]")
    downloaded = pd.to_datetime(rows["ingested_at"], utc=True).dt.tz_localize(None)
    downloaded = downloaded.dt.normalize().astype("datetime64[us]")

    is_first = ~rows.duplicated(keys)
    before = rows.groupby(keys)[values].shift()
    same = ((rows[values] == before) | (rows[values].isna() & before.isna())).all(axis=1)
    # Number the versions. A row that changed something else, such as the
    # release rule, keeps the number of the value it repeats.
    rows["version"] = (~same & ~is_first).groupby([rows[k] for k in keys]).cumsum()
    first_seen = downloaded.groupby([*(rows[k] for k in keys), rows["version"]]).transform("min")

    rows["revised"] = rows["version"] > 0
    later = rows[["release_date"]].assign(seen=first_seen).max(axis=1)
    rows["release_date"] = rows["release_date"].where(~rows["revised"], later)
    return rows


def latest_versions(rows, keys, values):
    """Keep only the newest version of each record."""
    versions = dated_versions(rows, keys, values)
    return versions.drop_duplicates(keys, keep="last").reset_index(drop=True)


def silver_storage(raw):
    rows = latest_versions(raw, ["series_id", "period_end"], ["value"])
    names = {s.series_id: s.name for s in config.STORAGE_SERIES}
    rows["region"] = rows["series_id"].map(names)
    rows["level_bcf"] = pd.to_numeric(rows["value"]).astype("float64")
    return rows[["region", "period_end", "release_date", "level_bcf", "revised", "series_id"]]


def silver_henry_hub(raw):
    """Flag the prices that EIA lists on days when the market was closed.

    They repeat the previous trading day's price, so they are not new trades.
    """
    rows = latest_versions(raw, ["series_id", "period_end"], ["value"])
    rows["price_usd_mmbtu"] = pd.to_numeric(rows["value"]).astype("float64")
    rows["market_closed"] = rows["period_end"].isin(market_holidays())
    return rows[
        ["period_end", "release_date", "price_usd_mmbtu", "market_closed", "revised", "series_id"]
    ]


def silver_weather(raw):
    rows = latest_versions(raw, ["city", "period_end"], ["high_f", "low_f"])
    rows["weight"] = rows["city"].map(config.city_weights())
    return rows[["city", "period_end", "release_date", "hdd", "cdd", "weight", "revised"]]


# Gold


def week_ending(days):
    """Return the Friday that ends each day's Saturday-to-Friday week."""
    return days + pd.to_timedelta((FRIDAY - days.dt.day_of_week) % 7, unit="D")


def same_date_in_prior_years(weeks, daily, by):
    """Look up each week's calendar date in each of the previous five years.

    Weeks are aligned by date, not by week number. The week ending December 11,
    2026 is compared with December 11 of 2021 to 2025, whatever weekday that
    was. February 29 is compared with February 28 in years without one.

    Returns one row per week and year. Only earlier years are used, never the
    average over the whole history, which would contain the future.
    """
    keys = weeks[[*by, "period_end"]]
    lookups = [
        keys.assign(years_ago=n, date=keys["period_end"] - pd.DateOffset(years=n))
        for n in range(1, config.TRAILING_YEARS + 1)
    ]
    daily = daily.rename(columns={"period_end": "date"})
    return pd.concat(lookups).merge(daily, how="left", on=[*by, "date"])


def daily_storage(storage):
    """Draw a straight line between weekly levels to estimate each day's level.

    EIA does this for its own averages, because the same date falls on a
    different weekday each year. We never draw a line across a missing week.
    """
    rows = storage[["region", "period_end", "release_date", "level_bcf"]]
    following = rows.assign(period_end=rows["period_end"] - 7 * DAY)
    pairs = rows.merge(following, how="left", on=["region", "period_end"], suffixes=("", "_next"))
    step = (pairs["level_bcf_next"] - pairs["level_bcf"]) / 7
    both_released = pairs[["release_date", "release_date_next"]].max(axis=1)
    between = [
        pairs.assign(
            period_end=pairs["period_end"] + n * DAY,
            level_bcf=pairs["level_bcf"] + n * step,
            release_date=both_released,
        )
        for n in range(1, 7)
    ]
    return pd.concat([rows, *between])[rows.columns].dropna(subset="level_bcf")


def gold_storage(storage):
    """Weekly level, net change, and comparisons with last year and five years."""
    weeks = storage[["region", "period_end", "release_date", "level_bcf"]]
    last_week = weeks.assign(period_end=weeks["period_end"] + 7 * DAY).rename(
        columns={"level_bcf": "last_week_bcf", "release_date": "last_week_release"}
    )
    prior = same_date_in_prior_years(weeks, daily_storage(storage), ["region"])
    groups = prior.groupby(["region", "period_end"])
    averages = groups.agg(
        five_year_avg_bcf=("level_bcf", "mean"),
        five_year_min_bcf=("level_bcf", "min"),
        five_year_max_bcf=("level_bcf", "max"),
        years=("level_bcf", "count"),
        prior_release=("release_date", "max"),
    ).reset_index()
    enough = averages["years"] == config.TRAILING_YEARS
    for column in ("five_year_avg_bcf", "five_year_min_bcf", "five_year_max_bcf"):
        averages[column] = averages[column].where(enough)
    year_ago = prior.loc[prior["years_ago"] == 1, ["region", "period_end", "level_bcf"]]

    gold = (
        weeks.merge(last_week, how="left", on=["region", "period_end"])
        .merge(year_ago.rename(columns={"level_bcf": "year_ago_bcf"}), on=["region", "period_end"])
        .merge(averages, on=["region", "period_end"])
    )
    gold["net_change_bcf"] = gold["level_bcf"] - gold["last_week_bcf"]
    gold["vs_year_ago_bcf"] = gold["level_bcf"] - gold["year_ago_bcf"]
    gold["surplus_bcf"] = gold["level_bcf"] - gold["five_year_avg_bcf"]
    gold["surplus_pct"] = 100 * gold["surplus_bcf"] / gold["five_year_avg_bcf"]
    gold["release_date"] = gold[["release_date", "last_week_release", "prior_release"]].max(axis=1)
    columns = [
        "region", "period_end", "release_date", "level_bcf", "net_change_bcf",
        "year_ago_bcf", "vs_year_ago_bcf",
        "five_year_avg_bcf", "five_year_min_bcf", "five_year_max_bcf",
        "surplus_bcf", "surplus_pct",
    ]  # fmt: skip
    return gold[columns].sort_values(["region", "period_end"]).reset_index(drop=True)


def gold_degree_days(weather):
    """Weekly city-weighted degree days, and the gap to their 5-year trailing normal."""
    weighted = weather.assign(
        hdd=weather["hdd"] * weather["weight"], cdd=weather["cdd"] * weather["weight"]
    )
    national = weighted.groupby("period_end").agg(
        hdd=("hdd", "sum"),
        cdd=("cdd", "sum"),
        release_date=("release_date", "max"),
        cities=("hdd", "count"),
    )
    national = national[national["cities"] == len(config.CITIES)].reset_index()

    # Total for the seven days ending on each date, not only on Fridays,
    # because last year's date was not a Friday.
    shifted = [national.assign(period_end=national["period_end"] + n * DAY) for n in range(7)]
    totals = (
        pd.concat(shifted)
        .groupby("period_end")
        .agg(
            hdd=("hdd", "sum"),
            cdd=("cdd", "sum"),
            release_date=("release_date", "max"),
            days=("hdd", "count"),
        )
    )
    totals = totals[totals["days"] == 7].drop(columns="days").reset_index()
    weeks = totals[totals["period_end"].dt.day_of_week == FRIDAY]

    prior = same_date_in_prior_years(weeks, totals, [])
    trailing_normal = (
        prior.groupby("period_end")
        .agg(
            hdd_5yr_trailing_normal=("hdd", "mean"),
            cdd_5yr_trailing_normal=("cdd", "mean"),
            years=("hdd", "count"),
            prior_release=("release_date", "max"),
        )
        .reset_index()
    )
    enough = trailing_normal["years"] == config.TRAILING_YEARS
    gold = weeks.merge(trailing_normal, on="period_end")
    for kind in ("hdd", "cdd"):
        gold[f"{kind}_5yr_trailing_normal"] = gold[f"{kind}_5yr_trailing_normal"].where(enough)
        gold[f"{kind}_anomaly"] = gold[kind] - gold[f"{kind}_5yr_trailing_normal"]
    gold["release_date"] = gold[["release_date", "prior_release"]].max(axis=1)
    columns = [
        "period_end", "release_date",
        "hdd", "hdd_5yr_trailing_normal", "hdd_anomaly",
        "cdd", "cdd_5yr_trailing_normal", "cdd_anomaly",
    ]  # fmt: skip
    return gold[columns].sort_values("period_end").reset_index(drop=True)


def gold_henry_hub(henry_hub):
    """Average the real trading days in each week. No day is ever filled in.

    price_days says how many prices are in the average, so a holiday week or a
    blank price is visible. A week still in progress is left out.
    """
    rows = henry_hub.assign(week=week_ending(henry_hub["period_end"]))
    rows = rows[~rows["market_closed"] & (rows["week"] <= henry_hub["period_end"].max())]
    gold = rows.groupby("week").agg(
        release_date=("release_date", "max"),
        henry_hub_avg=("price_usd_mmbtu", "mean"),
        price_days=("price_usd_mmbtu", "count"),
    )
    return gold.reset_index().rename(columns={"week": "period_end"})


def gold_market(storage, degree_days, henry_hub):
    """Join the three gold tables, keeping only weeks that all of them cover.

    The weather arrives a day after the storage report, so the newest storage
    week can be missing here for a day.
    """
    gold = storage.merge(
        degree_days.rename(columns={"release_date": "weather_release"}), on="period_end"
    ).merge(henry_hub.rename(columns={"release_date": "price_release"}), on="period_end")
    releases = ["release_date", "weather_release", "price_release"]
    gold["release_date"] = gold[releases].max(axis=1)
    gold = gold.drop(columns=releases[1:])
    return gold.sort_values(["region", "period_end"]).reset_index(drop=True)


def build_silver(raw_storage, raw_henry_hub, raw_weather):
    return {
        "storage": silver_storage(raw_storage),
        "henry_hub": silver_henry_hub(raw_henry_hub),
        "weather": silver_weather(raw_weather),
    }


def build_gold(silver):
    storage = gold_storage(silver["storage"])
    degree_days = gold_degree_days(silver["weather"])
    henry_hub = gold_henry_hub(silver["henry_hub"])
    return {
        "storage_weekly": storage,
        "degree_days_weekly": degree_days,
        "henry_hub_weekly": henry_hub,
        "market_weekly": gold_market(storage, degree_days, henry_hub),
    }


# Files


def save(tables, folder):
    """Write each table, replacing the old copy. Bronze can always rebuild it."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_parquet(folder / f"{name}.parquet", index=False)
        dates = table["period_end"]
        print(f"  {name}: {len(table)} rows, {dates.min():%Y-%m-%d} to {dates.max():%Y-%m-%d}")


def load(folder, names):
    missing = [name for name in names if not (folder / f"{name}.parquet").is_file()]
    if missing:
        raise RuntimeError(f"No {missing[0]} table in {folder}. Run python -m basis.transforms")
    return {name: pd.read_parquet(folder / f"{name}.parquet") for name in names}


def read_bronze(folder):
    tables = [bronze.read_all(folder / n) for n in ("eia_storage", "eia_henry_hub", "weather")]
    if any(table.empty for table in tables):
        raise RuntimeError(
            f"Raw data is missing in {folder}. "
            "Run python -m basis.ingest_eia and python -m basis.ingest_weather"
        )
    return tables


def print_latest_week(storage):
    """Print the newest week in the layout of EIA's report, to compare by hand."""
    latest = storage[storage["period_end"] == storage["period_end"].max()].set_index("region")
    print(f"\nStorage for the week ending {latest['period_end'].iloc[0]:%Y-%m-%d}, in Bcf")
    print(f"{'':14}{'level':>8}{'change':>8}{'year ago':>10}{'5-yr avg':>10}{'surplus':>9}")
    columns = ["level_bcf", "net_change_bcf", "year_ago_bcf", "five_year_avg_bcf", "surplus_pct"]
    for series in config.STORAGE_SERIES:
        level, change, year_ago, average, surplus = latest.loc[series.name, columns]
        print(
            f"{series.name:14}{level:8,.0f}{change:+8.0f}{year_ago:10,.0f}"
            f"{average:10,.0f}{surplus:+8.1f}%"
        )


def main():
    try:
        silver = build_silver(*read_bronze(config.BRONZE_DIR))
    except RuntimeError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    print("Silver (clean records)")
    save(silver, config.SILVER_DIR)
    gold = build_gold(silver)
    print("\nGold (weekly analysis)")
    save(gold, config.GOLD_DIR)
    print_latest_week(gold["storage_weekly"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
