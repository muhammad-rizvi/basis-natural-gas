"""Work out when each record became public.

EIA and Open-Meteo do not send a release date, so every date here is derived,
and each record stores which rule produced it. Where a rule has to guess, it
guesses late: a date that is too late only delays a forecast's inputs, while a
date that is too early would leak the future into a backtest.
"""

from datetime import date, timedelta

from pandas.tseries.holiday import USFederalHolidayCalendar

from basis import config

FRIDAY = 4

# Exceptions to the Thursday release, from https://ir.eia.gov/ngs/schedule.html
# as read on 2026-12-22. Key: Friday the week ended. Value: release date.
STORAGE_EXCEPTIONS = {
    date(2024, 12, 27): date(2025, 1, 3),
    date(2025, 1, 3): date(2025, 1, 8),
    date(2025, 6, 13): date(2025, 6, 18),
    date(2025, 11, 7): date(2025, 11, 14),
    date(2025, 11, 21): date(2025, 11, 26),
    date(2025, 12, 19): date(2025, 12, 29),
    date(2025, 12, 26): date(2025, 12, 31),
    date(2026, 11, 6): date(2026, 11, 13),
    date(2026, 11, 20): date(2026, 11, 25),
    date(2026, 12, 18): date(2026, 12, 23),
    date(2027, 11, 5): date(2027, 11, 10),
    date(2027, 11, 19): date(2027, 11, 24),
}
SCHEDULE_FIRST_WEEK = min(STORAGE_EXCEPTIONS)
SCHEDULE_LAST_WEEK = date(2027, 12, 24)

# EIA moved to today's five regions on this date and rebuilt their history back
# to 2010. Source: https://ir.eia.gov/ngs/faqregions.html
FIVE_REGIONS_PUBLISHED = date(2015, 11, 16)

_HOLIDAYS = {day.date() for day in USFederalHolidayCalendar().holidays("2009-01-01", "2035-12-31")}


def storage_release(period_end: date, is_region: bool) -> tuple[date, str]:
    """Return the release date and rule for a storage week ending on a Friday."""
    if period_end.weekday() != FRIDAY:
        raise ValueError(f"Storage week ending {period_end} is not a Friday")
    thursday = period_end + timedelta(days=6)
    if SCHEDULE_FIRST_WEEK <= period_end <= SCHEDULE_LAST_WEEK:
        release, rule = STORAGE_EXCEPTIONS.get(period_end, thursday), "derived_eia_schedule"
    else:
        # Older schedules are not on EIA's page. In weeks with a Tuesday to
        # Thursday holiday the report moved, sometimes earlier and sometimes
        # later, so we use Friday.
        shifted = any(thursday - timedelta(days=n) in _HOLIDAYS for n in range(3))
        release, rule = thursday + timedelta(days=int(shifted)), "derived_thursday_rule"
    if is_region and release < FIVE_REGIONS_PUBLISHED:
        return FIVE_REGIONS_PUBLISHED, "derived_region_rebuild"
    return release, rule


def henry_hub_release(trade_date: date) -> tuple[date, str]:
    """Return the first Wednesday after the trade date.

    EIA updates this series on Wednesdays with prices through Tuesday. When a
    federal holiday falls between Monday and Wednesday, we use Friday.
    """
    days_ahead = (2 - trade_date.weekday()) % 7 or 7
    wednesday = trade_date + timedelta(days=days_ahead)
    shifted = any(wednesday - timedelta(days=n) in _HOLIDAYS for n in range(3))
    return wednesday + timedelta(days=2 if shifted else 0), "derived_wednesday_rule"


def weather_release(day: date) -> tuple[date, str]:
    """Return the day by which ERA5 weather for this day is available."""
    return day + timedelta(days=config.WEATHER_DELAY_DAYS), "derived_era5_delay"
