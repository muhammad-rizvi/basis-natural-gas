# Basis

A natural gas market dashboard and forecast built on public EIA and weather data.

Work in progress. So far this repository downloads the raw data.

## Setup

Requires Python 3.11 or newer. Developed on 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
pytest
```

The tests run offline and need no API key.

## Find the EIA series

Copy `.env.example` to `.env`, add a free [EIA API key](https://www.eia.gov/opendata/), then run:

```bash
python -m basis.discover_eia
```

It prints the matching storage and Henry Hub series and saves nothing.

## Download the data

```bash
python -m basis.ingest_eia
python -m basis.ingest_weather
```

The files go to `data/bronze/`, which git ignores. Running a command again adds only new or revised rows.

| Folder | Contents | One row per |
|---|---|---|
| `eia_storage` | Working gas in storage, Lower 48 and five regions (Bcf) | series and week |
| `eia_henry_hub` | Henry Hub spot price ($/MMBtu) | trading day |
| `weather` | High, low, heating and cooling degree days (°F, base 65) | city and day |

`src/basis/config.py` is the data dictionary: each EIA series with its name, unit, frequency and source route, plus the cities.

### Dates

Each row has `period_end`, the day the number describes, and `release_date`, the day it became public. The sources do not send a release date, so `src/basis/release_dates.py` derives it, and `release_date_rule` names the rule used. Where a rule has to guess, it guesses late.

- **Storage:** the Thursday after the week ends, with the exceptions on [EIA's schedule](https://ir.eia.gov/ngs/schedule.html) for 2025 to 2027. For older weeks with a Tuesday to Thursday federal holiday it uses Friday.
- **Regional storage before November 2015:** November 16, 2015, when EIA [switched to these five regions](https://ir.eia.gov/ngs/faqregions.html) and rebuilt their history.
- **Henry Hub:** the next Wednesday, when EIA updates the series, or Friday after a Monday to Wednesday holiday.
- **Weather:** 7 days later, because ERA5 arrives about 5 days late.

### Known limits

- EIA sends today's version of each number, which can include corrections made after the first release. From the first download on, every revision is kept.
- One-off changes to the release schedule before 2025 are not included.
- The Henry Hub rule assumes that EIA's current weekly update pattern also held in earlier years.
- Henry Hub has no rows for weekends and holidays, and none are filled in. A trading day that EIA lists without a price is stored without one.
- City weights are 2020 Census metro populations. Population is a simple stand-in for gas demand, and six cities do not cover the whole country.
- ERA5 is a weather model's estimate for an area about 25 km wide, so it will not match a city's weather station exactly.
- Open-Meteo sets day boundaries without adjusting for daylight saving changes, so a day can be off by an hour.

Weather data by [Open-Meteo](https://open-meteo.com), based on ERA5, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Degree days are computed from it.
