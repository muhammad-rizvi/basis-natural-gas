"""Phase 4a: download the storage levels as EIA first published them.

Run with: python -m basis.ingest_originals

EIA's API gives today's version of each week. EIA also keeps a spreadsheet of
the original estimates since June 2015, described at
https://ir.eia.gov/ngs/revisions.html. The backtest uses it to see the number
that was public at the time. It needs no API key.

EIA updates the file only when it corrects something, so it can end months ago.
"""

import io
import sys
from datetime import UTC, datetime

import pandas as pd
import requests

from basis import bronze, config, release_dates

URL = "https://ir.eia.gov/ngs/revisions.xls"
ORIGINALS_DIR = config.BRONZE_DIR / "eia_storage_originals"
KEYS = ["series_id", "period_end"]
TIMEOUT_SECONDS = 60

COLUMNS = {
    "Total Lower 48": "Lower 48",
    "East Region": "East",
    "Midwest Region": "Midwest",
    "South Central Region": "South Central",
    "Mountain Region": "Mountain",
    "Pacific Region": "Pacific",
}


def read_sheet(content):
    """Return EIA's sheet as text, starting from its heading row."""
    sheet = pd.read_excel(io.BytesIO(content), header=None, dtype=object, engine="calamine")
    headings = sheet.index[sheet[0] == "Week ending"]
    if len(headings) != 1:
        raise ValueError("EIA's file has no single 'Week ending' heading. Its layout has changed")
    table = sheet.loc[headings[0] + 1 :].set_axis(list(sheet.loc[headings[0]]), axis=1)
    missing = {*COLUMNS, "Explanation"} - set(table.columns)
    if missing:
        raise ValueError(f"EIA's file is missing the columns {sorted(missing)}")
    return table


def to_rows(table):
    """Return one bronze row per series and week."""
    weeks = pd.to_datetime(table["Week ending"])
    if weeks.isna().any() or (weeks.diff().dropna() != pd.Timedelta(days=7)).any():
        raise ValueError("EIA's file skips or repeats a week")
    series_ids = {series.name: series.series_id for series in config.STORAGE_SERIES}
    rows = []
    for column, name in COLUMNS.items():
        for week, level, note in zip(weeks, table[column], table["Explanation"], strict=True):
            release, rule = release_dates.storage_release(week.date(), name != "Lower 48")
            rows.append(
                {
                    "series_id": series_ids[name],
                    "period_end": f"{week:%Y-%m-%d}",
                    "release_date": release.isoformat(),
                    "release_date_rule": rule,
                    "value": str(int(level)),
                    "explanation": "" if pd.isna(note) else str(note).strip(),
                }
            )
    return pd.DataFrame(rows)


def main():
    print("Downloading EIA's originally published storage levels.", flush=True)
    try:
        reply = requests.get(URL, timeout=TIMEOUT_SECONDS)
        reply.raise_for_status()
        rows = to_rows(read_sheet(reply.content))
        added = bronze.append_new(ORIGINALS_DIR, rows, KEYS, datetime.now(UTC))
    except (requests.RequestException, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    stored = bronze.read_latest(ORIGINALS_DIR, KEYS)
    print(
        f"\n{ORIGINALS_DIR.name}: {added} rows added, {len(stored)} records stored\n"
        f"  {len(COLUMNS)} series, {stored['period_end'].min()} to {stored['period_end'].max()}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
