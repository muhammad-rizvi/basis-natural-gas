from datetime import UTC, date, datetime, timedelta

import pytest

from basis import bronze, config, ingest_weather
from fakes import FakeReply

NOW = datetime(2010, 1, 10, 12, tzinfo=UTC)
LATER = datetime(2010, 1, 10, 13, tzinfo=UTC)


def answer(days, high=50.0, low=30.0):
    """Made-up temperatures in the format Open-Meteo documents."""
    return {
        "daily_units": {"temperature_2m_max": "°F", "temperature_2m_min": "°F"},
        "daily": {
            "time": days,
            "temperature_2m_max": [high] * len(days),
            "temperature_2m_min": [low] * len(days),
        },
    }


class FakeOpenMeteo:
    def get(self, url, params, timeout):
        start = date.fromisoformat(params["start_date"])
        count = (date.fromisoformat(params["end_date"]) - start).days + 1
        return FakeReply(answer([(start + timedelta(days=n)).isoformat() for n in range(count)]))


@pytest.mark.parametrize(
    ("high", "low", "expected"),
    [(50, 30, (25, 0)), (85, 65, (0, 10)), (70, 60, (0, 0))],
)
def test_degree_days(high, low, expected):
    assert ingest_weather.degree_days(high, low) == expected


def test_all_cities_are_stored_once_from_2010(tmp_path):
    # January 10 minus the 7-day delay leaves January 1 to 3.
    assert ingest_weather.ingest(FakeOpenMeteo(), tmp_path, NOW) == 3 * len(config.CITIES)
    assert ingest_weather.ingest(FakeOpenMeteo(), tmp_path, LATER) == 0
    stored = bronze.read_all(tmp_path)
    assert stored["period_end"].min() == config.START_DATE
    assert stored["release_date"].max() == "2010-01-10"
    assert set(stored["hdd"]) == {25.0}


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (answer(["2010-01-01"]), "days returned"),
        (answer(["2010-01-01", "2010-01-02"], high=None), "no temperature"),
    ],
)
def test_missing_days_or_temperatures_stop_ingestion(bad, message):
    with pytest.raises(ValueError, match=message):
        ingest_weather.to_rows(config.CITIES[0], bad, date(2010, 1, 1), date(2010, 1, 2))


def test_later_runs_ask_only_for_recent_days(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WEATHER_RECHECK_DAYS", 2)
    ingest_weather.ingest(FakeOpenMeteo(), tmp_path, NOW)
    stored = bronze.read_latest(tmp_path, ingest_weather.KEYS)
    assert ingest_weather.first_day_needed(stored) == date(2010, 1, 1)
    week_later = NOW + timedelta(days=7)
    assert ingest_weather.ingest(FakeOpenMeteo(), tmp_path, week_later) == 7 * len(config.CITIES)
    stored = bronze.read_latest(tmp_path, ingest_weather.KEYS)
    assert ingest_weather.first_day_needed(stored) == date(2010, 1, 8)

    # A city that is behind, or missing, is never skipped.
    behind = (stored["city"] == "Houston") & (stored["period_end"] > "2010-01-05")
    assert ingest_weather.first_day_needed(stored[~behind]) == date(2010, 1, 3)
    missing = stored[stored["city"] != "Houston"]
    assert ingest_weather.first_day_needed(missing) == date(2010, 1, 1)
