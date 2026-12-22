"""Phase 1b: download weekly gas storage and daily Henry Hub prices.

Run with: python -m basis.ingest_eia
"""

import sys
from datetime import UTC, date, datetime

import pandas as pd

from basis import bronze, config, release_dates
from basis.eia_client import EiaClient

STORAGE_DIR = config.BRONZE_DIR / "eia_storage"
HENRY_HUB_DIR = config.BRONZE_DIR / "eia_henry_hub"
KEYS = ["series_id", "period_end"]


def to_rows(series, raw_rows):
    """Turn EIA's rows into bronze rows. Values stay as the text EIA sent.

    No row is added for a missing day, so weekends and holidays stay visible
    as gaps in the Henry Hub prices.
    """
    rows = []
    for raw in raw_rows:
        if raw["series"] != series.series_id or raw["units"] != series.unit:
            raise ValueError(
                f"Expected {series.series_id} in {series.unit}, "
                f"but EIA sent {raw['series']} in {raw['units']}"
            )
        period_end = date.fromisoformat(raw["period"])
        if series is config.HENRY_HUB_SERIES:
            release, rule = release_dates.henry_hub_release(period_end)
        else:
            is_region = series.name != "Lower 48"
            release, rule = release_dates.storage_release(period_end, is_region)
        value = raw["value"]
        rows.append(
            {
                "series_id": series.series_id,
                "period_end": period_end.isoformat(),
                "release_date": release.isoformat(),
                "release_date_rule": rule,
                "value": None if value is None else str(value),
                "unit": raw["units"],
                "source_route": series.source_route,
            }
        )
    if not rows:
        raise ValueError(f"EIA returned no rows for {series.series_id}")
    return pd.DataFrame(rows)


def ingest(client, folder, all_series, now):
    """Download the series, store what is new, and print what is on disk."""
    downloaded = pd.concat(
        [to_rows(s, client.get_series(s, config.START_DATE)) for s in all_series],
        ignore_index=True,
    )
    added = bronze.append_new(folder, downloaded, KEYS, now)
    latest = bronze.read_latest(folder, KEYS)
    print(f"\n{folder.name}: {added} rows added, {len(latest)} records stored")
    for series in all_series:
        rows = latest[latest["series_id"] == series.series_id]
        last = rows.iloc[-1]
        print(
            f"  {series.name}: {len(rows)} rows, {rows['period_end'].iloc[0]} to "
            f"{last['period_end']}, {rows['value'].isna().sum()} without a value, "
            f"latest {last['value']} {last['unit']}"
        )
        missing = rows.loc[rows["value"].isna(), "period_end"]
        if len(missing):
            print(f"    no value from EIA on: {', '.join(missing)}")
    return added


def main():
    print("Downloading storage and Henry Hub prices from EIA.", flush=True)
    now = datetime.now(UTC)
    try:
        client = EiaClient(config.get_eia_api_key())
        ingest(client, STORAGE_DIR, config.STORAGE_SERIES, now)
        ingest(client, HENRY_HUB_DIR, [config.HENRY_HUB_SERIES], now)
    except (RuntimeError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
