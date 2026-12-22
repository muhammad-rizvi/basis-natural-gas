import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from basis import bronze, config, ingest_eia

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "eia_rows.json").read_text())
MONDAY = datetime(2026, 1, 5, tzinfo=UTC)
TUESDAY = datetime(2026, 1, 6, tzinfo=UTC)


class FakeClient:
    def get_series(self, series, start):
        kind = "henry_hub" if series is config.HENRY_HUB_SERIES else "storage"
        return [{"series": series.series_id, **row} for row in FIXTURE[kind]]


def test_storage_covers_all_six_series_and_reruns_add_nothing(tmp_path, capsys):
    folder = tmp_path / "eia_storage"
    assert ingest_eia.ingest(FakeClient(), folder, config.STORAGE_SERIES, MONDAY) == 12
    assert ingest_eia.ingest(FakeClient(), folder, config.STORAGE_SERIES, TUESDAY) == 0
    stored = bronze.read_all(folder)
    assert set(stored["series_id"]) == {s.series_id for s in config.STORAGE_SERIES}
    assert (stored["period_end"] < stored["release_date"]).all()
    assert set(stored["ingested_at"]) == {MONDAY.isoformat()}
    assert "South Central: 2 rows, 2010-01-01 to 2010-01-08" in capsys.readouterr().out


def test_regions_and_the_total_have_different_release_dates(tmp_path):
    ingest_eia.ingest(FakeClient(), tmp_path, config.STORAGE_SERIES, MONDAY)
    first = bronze.read_all(tmp_path).query("period_end == '2010-01-08'").set_index("series_id")
    assert first.loc["NW2_EPG0_SWO_R48_BCF", "release_date"] == "2010-01-14"
    assert first.loc["NW2_EPG0_SWO_R33_BCF", "release_date"] == "2015-11-16"


def test_henry_hub_days_are_never_filled_in(tmp_path, capsys):
    ingest_eia.ingest(FakeClient(), tmp_path, [config.HENRY_HUB_SERIES], MONDAY)
    stored = bronze.read_all(tmp_path)
    assert stored["period_end"].tolist() == ["2010-01-04", "2010-01-08", "2010-01-11"]
    assert stored["value"].isna().tolist() == [False, True, False]
    assert "no value from EIA on: 2010-01-08" in capsys.readouterr().out


def test_a_changed_unit_stops_ingestion():
    series = config.HENRY_HUB_SERIES
    raw = {"series": series.series_id, "period": "2010-01-04", "value": "1", "units": "OTHER"}
    with pytest.raises(ValueError, match="OTHER"):
        ingest_eia.to_rows(series, [raw])
