from datetime import UTC, datetime

import pandas as pd
import pytest

from basis import bronze

MONDAY = datetime(2026, 1, 5, tzinfo=UTC)
TUESDAY = datetime(2026, 1, 6, tzinfo=UTC)
WEDNESDAY = datetime(2026, 1, 7, tzinfo=UTC)


def rows(**values):
    return pd.DataFrame({"day": list(values), "value": list(values.values())})


def test_running_twice_adds_nothing(tmp_path):
    data = rows(a="1", b=None)
    assert bronze.append_new(tmp_path, data, ["day"], MONDAY) == 2
    assert bronze.append_new(tmp_path, data, ["day"], TUESDAY) == 0
    assert len(list(tmp_path.iterdir())) == 1


def test_a_revision_is_added_and_the_original_is_kept(tmp_path):
    bronze.append_new(tmp_path, rows(a="1", b="2"), ["day"], MONDAY)
    first_file = next(tmp_path.iterdir())
    before = first_file.read_bytes()
    assert bronze.append_new(tmp_path, rows(a="1", b="9", c="3"), ["day"], TUESDAY) == 2
    assert first_file.read_bytes() == before
    assert len(bronze.read_all(tmp_path)) == 4
    assert bronze.read_latest(tmp_path, ["day"])["value"].tolist() == ["1", "9", "3"]
    # A number that changes back is a new version too.
    assert bronze.append_new(tmp_path, rows(b="2"), ["day"], WEDNESDAY) == 1
    assert bronze.read_latest(tmp_path, ["day"])["value"].tolist() == ["1", "2", "3"]


def test_a_repeated_record_is_rejected(tmp_path):
    twice = pd.concat([rows(a="1"), rows(a="2")])
    with pytest.raises(ValueError, match="repeats"):
        bronze.append_new(tmp_path, twice, ["day"], MONDAY)


def test_a_stored_file_is_never_overwritten(tmp_path):
    bronze.append_new(tmp_path, rows(a="1"), ["day"], MONDAY)
    with pytest.raises(FileExistsError):
        bronze.append_new(tmp_path, rows(a="2"), ["day"], MONDAY)
    assert bronze.read_all(tmp_path)["value"].tolist() == ["1"]
