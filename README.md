# Basis

A natural gas market dashboard and forecast built on public EIA and weather data.

Work in progress. So far this repository downloads the raw data, builds clean weekly tables from it, and checks them.

## Setup

Requires Python 3.11 or newer. Developed on 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
pytest
```

The tests run offline and need no API key. One test compares the Databricks notebook with the pandas code. It is skipped unless you install Java 17 or newer and run `python -m pip install -e ".[dev,spark]"`. CI always runs it.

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

## Build and check the tables

```bash
python -m basis.transforms
python -m basis.quality
```

The first command rebuilds everything in `data/silver/` and `data/gold/` from bronze. The second prints a pass or fail for each check, and exits with an error if one fails.

- **Bronze** is the raw download, never changed.
- **Silver** has one typed row per record: the newest version of each number.
- **Gold** has one row per week, Saturday to Friday, ready for charts and the forecast.

| Gold table | Contents |
|---|---|
| `storage_weekly` | Level, net change, last year, 5-year average, minimum and maximum, surplus or deficit, by region |
| `degree_days_weekly` | City-weighted heating and cooling degree days, normal, and difference from normal |
| `henry_hub_weekly` | Average price, and how many trading days are in it |
| `market_weekly` | The three tables joined, for weeks that all of them cover |

`notebooks/databricks_pipeline.py` builds the same tables in PySpark. Its first cell explains how to run it on Databricks.

### How the weekly numbers are defined

- **Same date in earlier years:** last year and the 5-year average use the same calendar date, on a straight line between the two nearest weekly levels. This is [EIA's method](https://ir.eia.gov/ngs/methodology.html), and a test checks it against a published EIA report.
- **Normal degree days:** the average of the same seven calendar days in the previous five years. A longer average over the whole history would put future weather into past rows.
- **Weekly price:** the average of the trading days in the week. Nothing is filled in. EIA repeats the previous day's price on some market holidays, mostly from 2015 to 2019, and those copies are left out.
- **Not enough history:** the value is blank. Five-year numbers start in January 2015.

### Quality checks

| Check | Fails when |
|---|---|
| Duplicates | A record appears twice |
| Missing weeks, missing weather days | A region or city skips a date |
| Blanks | A value is missing for a reason we do not know |
| Regions against the total | The five regions differ from the Lower 48 by more than 2 Bcf |
| Last week plus net change | The Lower 48 total last week, plus the five regional changes, differs from this week's total by more than 3 Bcf |
| Price days | A week has fewer than 3 prices |
| Release dates | A row was released on or before the day it describes |
| Freshness | A storage report that is already out is missing, or prices or weather are over 14 days old |

The net change in the reconciliation comes from the regions because a change computed from the total itself would always add up.

### Dates

Each row has `period_end`, the day the number describes, and `release_date`, the day it became public. The sources do not send a release date, so `src/basis/release_dates.py` derives it, and `release_date_rule` names the rule used. Where a rule has to guess, it guesses late.

- **Storage:** the Thursday after the week ends, with the exceptions on [EIA's schedule](https://ir.eia.gov/ngs/schedule.html) for 2025 to 2027. For older weeks with a Tuesday to Thursday federal holiday it uses Friday.
- **Regional storage before November 2015:** November 16, 2015, when EIA [switched to these five regions](https://ir.eia.gov/ngs/faqregions.html) and rebuilt their history.
- **Henry Hub:** the next Wednesday, when EIA updates the series, or Friday after a Monday to Wednesday holiday.
- **Weather:** 7 days later, because ERA5 arrives about 5 days late.
- **Revised numbers:** the day we first downloaded the new value, if that is later.
- **Weekly tables:** the latest release date among everything in the row, including earlier years.

### Known limits

- EIA sends today's version of each number, which can include corrections made after the first release. From the first download on, every revision is kept. For example, for the week ending March 20, 2026, EIA first published 1,829 Bcf for the Lower 48 and now gives 1,818.
- One-off changes to the release schedule before 2025 are not included.
- The Henry Hub rule assumes that EIA's current weekly update pattern also held in earlier years.
- Henry Hub has no rows for weekends and holidays, and none are filled in. A trading day that EIA lists without a price is stored without one.
- City weights are 2020 Census metro populations. Population is a simple stand-in for gas demand, and six cities do not cover the whole country.
- ERA5 is a weather model's estimate for an area about 25 km wide, so it will not match a city's weather station exactly.
- Open-Meteo sets day boundaries without adjusting for daylight saving changes, so a day can be off by an hour.

Weather data by [Open-Meteo](https://open-meteo.com), based on ERA5, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Degree days are computed from it.
