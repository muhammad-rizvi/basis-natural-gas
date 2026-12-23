"""Phase 1c: download daily temperatures and compute degree days.

Run with: python -m basis.ingest_weather

Source: ERA5 reanalysis from Open-Meteo (https://open-meteo.com), free for
non-commercial use without a key. We ask for ERA5 by name because the default
mixes in newer models from 2017 on, which could look like a change in climate.
"""

import sys
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import requests

from basis import bronze, config, release_dates
from basis.http_json import get_json

URL = "https://archive-api.open-meteo.com/v1/archive"
WEATHER_DIR = config.BRONZE_DIR / "weather"
KEYS = ["city", "period_end"]


def degree_days(high_f, low_f):
    """Return (heating, cooling) degree days from a day's high and low.

    A day averaging 40°F has 25 heating degree days. One averaging 75°F has 10
    cooling degree days.
    """
    gap = config.DEGREE_DAY_BASE_F - (high_f + low_f) / 2
    return max(gap, 0.0), max(-gap, 0.0)


def fetch_city(session, city, start, end):
    """Return Open-Meteo's answer for one city."""
    params = {
        "latitude": city.latitude,
        "longitude": city.longitude,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": "temperature_2m_max,temperature_2m_min",
        "temperature_unit": "fahrenheit",
        "timezone": city.timezone,
        "models": "era5",
    }
    return get_json(session, URL, params, f"{city.name} weather")


def to_rows(city, answer, start, end):
    """Turn one city's answer into bronze rows, checking that no day is missing."""
    units = answer["daily_units"]
    if {units["temperature_2m_max"], units["temperature_2m_min"]} != {"°F"}:
        raise ValueError(f"{city.name}: temperatures are not in °F")
    daily = answer["daily"]
    expected = [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]
    if daily["time"] != expected:
        raise ValueError(f"{city.name}: the days returned are not {start} to {end}")
    rows = []
    for day, high, low in zip(
        daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"], strict=True
    ):
        if high is None or low is None:
            raise ValueError(f"{city.name}: no temperature for {day}")
        heating, cooling = degree_days(high, low)
        release, rule = release_dates.weather_release(date.fromisoformat(day))
        rows.append(
            {
                "city": city.name,
                "period_end": day,
                "release_date": release.isoformat(),
                "release_date_rule": rule,
                "high_f": float(high),
                "low_f": float(low),
                "hdd": heating,
                "cdd": cooling,
                "source": "open-meteo era5",
            }
        )
    return pd.DataFrame(rows)


def first_day_needed(stored):
    """Return the first day to ask for: all of history once, then only recent days.

    Open-Meteo's free limit counts days, so asking for 17 years every week could
    use it up. A city that is behind the others decides, so no gap is left.
    """
    start = date.fromisoformat(config.START_DATE)
    if stored.empty or set(stored["city"]) != {city.name for city in config.CITIES}:
        return start
    newest = date.fromisoformat(stored.groupby("city")["period_end"].max().min())
    return max(start, newest - timedelta(days=config.WEATHER_RECHECK_DAYS))


def ingest(session, folder, now):
    """Download all cities, store what is new, and print what is on disk."""
    start = first_day_needed(bronze.read_latest(folder, KEYS))
    end = now.date() - timedelta(days=config.WEATHER_DELAY_DAYS)
    downloaded = pd.concat(
        [to_rows(c, fetch_city(session, c, start, end), start, end) for c in config.CITIES],
        ignore_index=True,
    )
    added = bronze.append_new(folder, downloaded, KEYS, now)
    latest = bronze.read_latest(folder, KEYS)
    print(f"\n{folder.name}: {added} rows added, {len(latest)} records stored")
    weights = config.city_weights()
    for city in config.CITIES:
        rows = latest[latest["city"] == city.name]
        years = len(rows) / 365.25
        print(
            f"  {city.name} (weight {weights[city.name]:.1%}): {len(rows)} days, "
            f"{rows['period_end'].iloc[0]} to {rows['period_end'].iloc[-1]}, "
            f"about {rows['hdd'].sum() / years:.0f} HDD and "
            f"{rows['cdd'].sum() / years:.0f} CDD a year"
        )
    return added


def main():
    print("Downloading daily temperatures from Open-Meteo.", flush=True)
    try:
        ingest(requests.Session(), WEATHER_DIR, datetime.now(UTC))
    except (RuntimeError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
