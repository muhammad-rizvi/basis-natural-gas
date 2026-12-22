import io

import pandas as pd
import pytest

from basis import ingest_originals

HEADINGS = [
    "Week ending", "Source", "East Region", "Midwest Region", "Mountain Region",
    "Pacific Region", "South Central Region", "Salt", "NonSalt", "Total Lower 48", "Explanation",
]  # fmt: skip
# The first two weeks in EIA's file, as downloaded on 2026-12-22.
WEEKS = [
    [pd.Timestamp("2015-06-19"), "EIA-912", 524, 517, 150, 333, 982, 295, 686, 2506, None],
    [pd.Timestamp("2015-06-26"), "EIA-912", 552, 546, 155, 333, 993, 292, 700, 2579, " A note. "],
]


def workbook(weeks, headings=HEADINGS):
    """Return a spreadsheet laid out like EIA's: a remark, the headings, the weeks."""
    file = io.BytesIO()
    rows = [["1. A remark"] + [None] * (len(headings) - 1), headings, *weeks]
    pd.DataFrame(rows).to_excel(file, header=False, index=False)
    return file.getvalue()


def test_reads_every_series_with_its_note():
    rows = ingest_originals.to_rows(ingest_originals.read_sheet(workbook(WEEKS)))
    assert len(rows) == 6 * 2
    assert not rows.duplicated(ingest_originals.KEYS).any()
    total = rows[rows["series_id"] == "NW2_EPG0_SWO_R48_BCF"]
    assert total["period_end"].tolist() == ["2015-06-19", "2015-06-26"]
    assert total["value"].tolist() == ["2506", "2579"]
    assert total["release_date"].tolist() == ["2015-06-25", "2015-07-02"]
    assert total["explanation"].tolist() == ["", "A note."]
    south_central = rows[rows["series_id"] == "NW2_EPG0_SWO_R33_BCF"]
    assert south_central["value"].tolist() == ["982", "993"]


def test_stops_when_the_layout_changes():
    renamed = [h.replace("Total Lower 48", "Total") for h in HEADINGS]
    with pytest.raises(ValueError, match="Total Lower 48"):
        ingest_originals.read_sheet(workbook(WEEKS, renamed))
    with pytest.raises(ValueError, match="Week ending"):
        ingest_originals.read_sheet(workbook(WEEKS, ["Week", *HEADINGS[1:]]))


def test_stops_when_a_week_is_missing():
    later = [pd.Timestamp("2015-07-10"), *WEEKS[1][1:]]
    with pytest.raises(ValueError, match="skips"):
        ingest_originals.to_rows(ingest_originals.read_sheet(workbook([*WEEKS, later])))
