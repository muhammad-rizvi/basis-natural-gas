"""Build made-up bronze tables, long enough for five-year averages.

The numbers follow simple formulas, so they are the same on every run. They are
not market data.
"""

import math
from pathlib import Path

import pandas as pd

from basis import config, release_dates

FIXTURES = Path(__file__).parent / "fixtures"
FIRST_DOWNLOAD = "2016-07-01T12:00:00+00:00"
SECOND_DOWNLOAD = "2016-08-01T12:00:00+00:00"
LAST_DAY = "2016-06-24"  # a Friday


def storage_row(series, day, level, downloaded=FIRST_DOWNLOAD):
    release, rule = release_dates.storage_release(day.date(), series.name != "Lower 48")
    return {
        "series_id": series.series_id,
        "period_end": f"{day:%Y-%m-%d}",
        "release_date": release.isoformat(),
        "release_date_rule": rule,
        "value": str(level),
        "unit": series.unit,
        "source_route": series.source_route,
        "ingested_at": downloaded,
    }


def storage_from_csv(name):
    """Read a small table with one column per region into bronze rows."""
    table = pd.read_csv(FIXTURES / name, parse_dates=["period_end"], index_col="period_end")
    return pd.DataFrame(
        storage_row(series, day, table.loc[day, series.name])
        for series in config.STORAGE_SERIES
        for day in table.index
    )


def storage():
    rows = []
    for week, day in enumerate(pd.date_range(config.START_DATE, LAST_DAY, freq="7D")):
        levels = [
            500 + 40 * n + week % 9 + round(200 * math.sin(week / 8.3 + n / 5))
            for n in range(1, len(config.STORAGE_SERIES))
        ]
        for series, level in zip(config.STORAGE_SERIES, [sum(levels), *levels], strict=True):
            rows.append(storage_row(series, day, level))
    return pd.DataFrame(rows)


def originals(corrected):
    """Return EIA's original figures: the same as storage(), except these Lower 48 weeks."""
    rows = storage()
    rows = rows[rows["period_end"] >= "2015-06-19"].assign(explanation="")
    total = rows["series_id"] == config.STORAGE_SERIES[0].series_id
    for period_end, level in corrected.items():
        rows.loc[total & (rows["period_end"] == period_end), "value"] = str(level)
    return rows


def henry_hub():
    rows = []
    for n, day in enumerate(pd.bdate_range("2010-01-04", LAST_DAY)):
        if day == pd.Timestamp("2015-04-03"):
            continue  # Good Friday
        release, rule = release_dates.henry_hub_release(day.date())
        rows.append(
            {
                "series_id": config.HENRY_HUB_SERIES.series_id,
                "period_end": f"{day:%Y-%m-%d}",
                "release_date": release.isoformat(),
                "release_date_rule": rule,
                "value": str(round(3 + math.sin(n / 40), 2)),
                "ingested_at": FIRST_DOWNLOAD,
            }
        )
    return pd.DataFrame(rows)


def weather():
    rows = []
    for c, city in enumerate(config.CITIES):
        for n, day in enumerate(pd.date_range(config.START_DATE, LAST_DAY)):
            gap = 25 * math.cos(2 * math.pi * n / 365.25) + 3 * math.sin(n) - c
            release, rule = release_dates.weather_release(day.date())
            rows.append(
                {
                    "city": city.name,
                    "period_end": f"{day:%Y-%m-%d}",
                    "release_date": release.isoformat(),
                    "release_date_rule": rule,
                    "high_f": 75 - gap,
                    "low_f": 55 - gap,
                    "hdd": max(gap, 0.0),
                    "cdd": max(-gap, 0.0),
                    "ingested_at": FIRST_DOWNLOAD,
                }
            )
    return pd.DataFrame(rows)
