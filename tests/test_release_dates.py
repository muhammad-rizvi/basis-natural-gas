from datetime import date, timedelta

import pytest

from basis.release_dates import henry_hub_release, storage_release, weather_release


@pytest.mark.parametrize(
    ("week_ending", "released", "rule"),
    [
        # Normal weeks, inside and before EIA's published schedule
        (date(2026, 12, 11), date(2026, 12, 17), "derived_eia_schedule"),
        (date(2024, 3, 8), date(2024, 3, 14), "derived_thursday_rule"),
        # Listed exceptions: Christmas 2025 (later) and Thanksgiving 2026 (earlier)
        (date(2025, 12, 19), date(2025, 12, 29), "derived_eia_schedule"),
        (date(2026, 11, 20), date(2026, 11, 25), "derived_eia_schedule"),
        # Holiday week before the published schedule: use Friday
        (date(2023, 11, 17), date(2023, 11, 24), "derived_thursday_rule"),
        # A Monday holiday does not move the report
        (date(2024, 5, 24), date(2024, 5, 30), "derived_thursday_rule"),
    ],
)
def test_storage_release(week_ending, released, rule):
    assert storage_release(week_ending, is_region=False) == (released, rule)


def test_region_history_was_not_public_before_the_2015_change():
    assert storage_release(date(2012, 6, 1), is_region=True)[0] == date(2015, 11, 16)
    assert storage_release(date(2012, 6, 1), is_region=False)[0] == date(2012, 6, 7)
    assert storage_release(date(2015, 11, 13), is_region=True)[0] == date(2015, 11, 19)


def test_a_storage_week_must_end_on_friday():
    with pytest.raises(ValueError, match="not a Friday"):
        storage_release(date(2026, 12, 10), is_region=False)


@pytest.mark.parametrize(
    ("traded", "released"),
    [
        (date(2026, 12, 15), date(2026, 12, 16)),  # Tuesday: out the next day
        (date(2026, 12, 16), date(2026, 12, 23)),  # Wednesday: waits a week
        (date(2026, 1, 16), date(2026, 1, 23)),  # Monday holiday: use Friday
    ],
)
def test_henry_hub_release(traded, released):
    assert henry_hub_release(traded) == (released, "derived_wednesday_rule")


def test_nothing_is_released_before_its_period_ends():
    for n in range(7000):
        day = date(2010, 1, 1) + timedelta(days=n)
        assert henry_hub_release(day)[0] > day
        assert weather_release(day)[0] > day
        if day.weekday() == 4:
            assert storage_release(day, is_region=True)[0] > day
