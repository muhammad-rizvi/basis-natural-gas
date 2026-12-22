"""Phase 2: check the silver and gold tables, and fail loudly if one is wrong.

Run with: python -m basis.quality
The command exits with an error code when any check fails.
"""

import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from basis import config, release_dates, transforms

TOTAL = "Lower 48"
REGIONS = [s.name for s in config.STORAGE_SERIES if s.name != TOTAL]

# EIA rounds each number on its own, so sums can be slightly off.
LEVEL_TOLERANCE_BCF = 2
# A weekly change compares two rounded weeks, so it can be off by more. Evidence
# from 884 weekly changes, January 2010 to December 11, 2026: 2 miss by 3 Bcf
# (weeks ending 2011-12-23 and 2013-07-26) and none by more. A limit of 2 would
# fail those two weeks because of rounding alone.
CHANGE_TOLERANCE_BCF = 3

# Thanksgiving and Christmas weeks can have only three trading days.
MIN_PRICE_DAYS = 3
MAX_DAYS_BEHIND = 14

KEYS = {
    "storage": ["region", "period_end"],
    "henry_hub": ["period_end"],
    "weather": ["city", "period_end"],
    "storage_weekly": ["region", "period_end"],
    "degree_days_weekly": ["period_end"],
    "henry_hub_weekly": ["period_end"],
    "market_weekly": ["region", "period_end"],
}
# Columns that can only be blank while there is not enough history yet.
HISTORY_NEEDED = {
    "net_change_bcf": pd.DateOffset(days=7),
    "year_ago_bcf": pd.DateOffset(years=1),
    "vs_year_ago_bcf": pd.DateOffset(years=1),
    "five_year_avg_bcf": pd.DateOffset(years=5),
    "five_year_min_bcf": pd.DateOffset(years=5),
    "five_year_max_bcf": pd.DateOffset(years=5),
    "surplus_bcf": pd.DateOffset(years=5),
    "surplus_pct": pd.DateOffset(years=5),
    # A week of weather also needs the six days before its Friday.
    "hdd_5yr_trailing_normal": pd.DateOffset(years=5, days=6),
    "hdd_anomaly": pd.DateOffset(years=5, days=6),
    "cdd_5yr_trailing_normal": pd.DateOffset(years=5, days=6),
    "cdd_anomaly": pd.DateOffset(years=5, days=6),
}


@dataclass(frozen=True)
class Result:
    check: str
    passed: bool
    detail: str


def _result(check, problems, summary):
    """Pass when there are no problems. Otherwise show the first few."""
    if not problems:
        return Result(check, True, summary)
    more = f" and {len(problems) - 3} more" if len(problems) > 3 else ""
    return Result(check, False, "; ".join(problems[:3]) + more)


def no_duplicates(tables):
    problems = [
        f"{name} has {table.duplicated(KEYS[name]).sum()} repeated records"
        for name, table in tables.items()
        if table.duplicated(KEYS[name]).any()
    ]
    return _result("No duplicate records", problems, f"{len(tables)} tables")


def no_missing_dates(table, by, names, step_days, label):
    """Every name must have every date from the start to the newest one."""
    first = pd.Timestamp(config.START_DATE)
    expected = pd.date_range(first, table["period_end"].max(), freq=f"{step_days}D")
    problems = []
    for name in names:
        dates = table.loc[table[by] == name, "period_end"]
        problems += [f"{name} has no {day:%Y-%m-%d}" for day in expected.difference(dates)]
        problems += [f"{name} has unexpected {d:%Y-%m-%d}" for d in dates[~dates.isin(expected)]]
    return _result(label, problems, f"{len(expected):,} dates for each of {len(names)}")


def no_unexpected_blanks(tables):
    """Blanks are allowed only for a known reason, such as too little history."""
    start = pd.Timestamp(config.START_DATE)
    problems = []
    for name, table in tables.items():
        for column in table.columns:
            blank = table[column].isna()
            if column in HISTORY_NEEDED:
                blank &= table["period_end"] >= start + HISTORY_NEEDED[column]
            if column == "price_usd_mmbtu":
                blank &= ~table["period_end"].isin(pd.to_datetime(config.KNOWN_BLANK_PRICES))
            if blank.any():
                first = table.loc[blank, "period_end"].min()
                problems.append(f"{name}.{column} has {blank.sum()} blanks, first {first:%Y-%m-%d}")
    known = ", ".join(config.KNOWN_BLANK_PRICES)
    return _result("No unexpected blanks", problems, f"known blank price: {known}")


def _levels(storage):
    rows = storage.drop_duplicates(KEYS["storage"], keep="last")
    levels = rows.pivot(index="period_end", columns="region", values="level_bcf").sort_index()
    return levels.reindex(columns=[*REGIONS, TOTAL])


def _over(gap, tolerance, what):
    # A blank gap is a problem too, so ask for what is within the tolerance.
    bad = gap[~(gap.abs() <= tolerance)]
    return [f"{day:%Y-%m-%d}: {what} by {value:+.0f} Bcf" for day, value in bad.items()]


def regions_add_up(storage):
    """The five regions must add up to EIA's own Lower 48 total."""
    levels = _levels(storage)
    gap = levels[REGIONS].sum(axis=1, skipna=False) - levels[TOTAL]
    return _result(
        f"Regions add up to the Lower 48 (±{LEVEL_TOLERANCE_BCF} Bcf)",
        _over(gap, LEVEL_TOLERANCE_BCF, "regions differ from the total"),
        f"largest gap {gap.abs().max():.0f} Bcf in {len(gap)} weeks",
    )


def weeks_roll_forward(storage):
    """This week's total must equal last week's total plus the net change.

    If the net change came from the same total, this could never fail. So it
    comes from the five regions, which EIA publishes as separate numbers.
    """
    levels = _levels(storage)
    net_change = levels[REGIONS].diff().sum(axis=1, skipna=False)
    gap = (levels[TOTAL].shift() + net_change - levels[TOTAL]).iloc[1:]
    return _result(
        f"Last week plus net change gives this week (±{CHANGE_TOLERANCE_BCF} Bcf)",
        _over(gap, CHANGE_TOLERANCE_BCF, "last week plus regional changes is off"),
        f"largest gap {gap.abs().max():.0f} Bcf in {len(gap)} weeks",
    )


def enough_price_days(henry_hub_weekly):
    few = henry_hub_weekly[henry_hub_weekly["price_days"] < MIN_PRICE_DAYS]
    problems = [
        f"week ending {day:%Y-%m-%d} has {count} prices"
        for day, count in zip(few["period_end"], few["price_days"], strict=True)
    ]
    short = (henry_hub_weekly["price_days"] < 5).sum()
    return _result(
        f"At least {MIN_PRICE_DAYS} prices in every week",
        problems,
        f"{short} of {len(henry_hub_weekly)} weeks have fewer than 5",
    )


def released_after_period(tables):
    problems = [
        f"{name} has {bad.sum()} rows released on or before period_end"
        for name, table in tables.items()
        if (bad := ~(table["release_date"] > table["period_end"])).any()
    ]
    return _result("Released after the period ends", problems, f"{len(tables)} tables")


def is_fresh(silver, today):
    """Storage must include every report due before today. The rest gets 14 days."""
    problems = []
    friday = today - timedelta(days=(today.weekday() - release_dates.FRIDAY) % 7)
    while release_dates.storage_release(friday, is_region=False)[0] >= today:
        friday -= timedelta(days=7)
    newest = silver["storage"]["period_end"].max()
    if newest.date() < friday:
        problems.append(f"storage ends {newest:%Y-%m-%d} but {friday} is out")
    for name in ("henry_hub", "weather"):
        last = silver[name]["period_end"].max().date()
        if (today - last).days > MAX_DAYS_BEHIND:
            problems.append(f"{name} ends {last}, over {MAX_DAYS_BEHIND} days ago")
    released = silver["storage"]["release_date"].max()
    return _result("Data is up to date", problems, f"latest storage release {released:%Y-%m-%d}")


def run_checks(silver, gold, today: date):
    tables = {**silver, **gold}
    cities = [city.name for city in config.CITIES]
    return [
        no_duplicates(tables),
        no_missing_dates(silver["storage"], "region", [*REGIONS, TOTAL], 7, "No missing weeks"),
        no_missing_dates(silver["weather"], "city", cities, 1, "No missing weather days"),
        no_unexpected_blanks(tables),
        regions_add_up(silver["storage"]),
        weeks_roll_forward(silver["storage"]),
        enough_price_days(gold["henry_hub_weekly"]),
        released_after_period(tables),
        is_fresh(silver, today),
    ]


def main():
    today = datetime.now(UTC).date()
    try:
        silver = transforms.load(config.SILVER_DIR, ["storage", "henry_hub", "weather"])
        gold = transforms.load(
            config.GOLD_DIR,
            ["storage_weekly", "degree_days_weekly", "henry_hub_weekly", "market_weekly"],
        )
    except RuntimeError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    print(f"Data quality report, {today}\n")
    results = run_checks(silver, gold, today)
    for result in results:
        print(f"{'PASS' if result.passed else 'FAIL'}  {result.check}: {result.detail}")
    revised = sum(int(table["revised"].sum()) for table in silver.values())
    closed = int(silver["henry_hub"]["market_closed"].sum())
    print(f"\nFor information: {revised} records revised since the first download.")
    print(f"{closed} prices fall on market holidays and are left out of weekly averages.")
    failed = sum(not result.passed for result in results)
    print(f"\n{len(results) - failed} of {len(results)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
