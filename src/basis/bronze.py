"""Append-only raw storage.

Each run may add one Parquet file and never changes an old one. Only rows that
are new, or that differ from the latest stored version, are written. So running
twice adds nothing, and a revised number is kept next to the original.
"""

from datetime import datetime
from pathlib import Path

import pandas as pd


def read_all(folder: Path) -> pd.DataFrame:
    """Return every stored row, including older versions of revised rows."""
    files = sorted(folder.glob("*.parquet"))
    if not files:
        return pd.DataFrame()
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def read_latest(folder: Path, keys: list[str]) -> pd.DataFrame:
    """Return the most recently ingested version of each record."""
    rows = read_all(folder)
    if rows.empty:
        return rows
    rows = rows.sort_values("ingested_at", kind="stable").drop_duplicates(keys, keep="last")
    return rows.sort_values(keys).reset_index(drop=True)


def append_new(folder: Path, rows: pd.DataFrame, keys: list[str], now: datetime) -> int:
    """Store the rows that are new or changed. Return how many were written."""
    if rows.duplicated(keys).any():
        raise ValueError(f"The download repeats a record for the same {', '.join(keys)}")
    stored = read_latest(folder, keys)
    if not stored.empty:
        # A row is unchanged only if every column matches.
        compared = rows.merge(
            stored.drop(columns="ingested_at"), how="left", on=list(rows.columns), indicator=True
        )
        rows = rows[(compared["_merge"] == "left_only").to_numpy()]
    if rows.empty:
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{now:%Y%m%dT%H%M%S%fZ}.parquet"
    if target.exists():
        raise FileExistsError(f"{target.name} is already stored, and bronze is never overwritten")
    # Write under another name first, so an interrupted run leaves no half file.
    partial = target.with_suffix(".partial")
    rows.assign(ingested_at=now.isoformat()).to_parquet(partial, index=False)
    partial.rename(target)
    return len(rows)
