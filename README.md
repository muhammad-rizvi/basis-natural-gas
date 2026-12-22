# Basis

A natural gas market dashboard and forecast built on public EIA and weather data.

Work in progress. So far this repository downloads the raw data, builds clean weekly tables from it, checks them, and shows them in a dashboard.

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
| `degree_days_weekly` | City-weighted heating and cooling degree days, their 5-year trailing normal, and the difference from it |
| `henry_hub_weekly` | Average price, and how many trading days are in it |
| `market_weekly` | The three tables joined, for weeks that all of them cover |

`notebooks/databricks_pipeline.py` builds the same tables in PySpark. Its first cell explains how to run it on Databricks.

### How the weekly numbers are defined

- **5-year average, aligned by calendar date:** the week ending December 11, 2026 is compared with December 11 of each year from 2021 to 2025, not with "week 50". That date is rarely a Friday, so its level comes from a straight line between the Fridays on either side: December 11, 2025 is 6/7 of the way from December 5 to December 12. The five levels are then averaged. Last year's level is found the same way. This is [EIA's method](https://ir.eia.gov/ngs/methodology.html). February 29 is compared with February 28 in years without one, which is our own choice.
- **5-year trailing normal, for degree days:** the average of the same seven calendar days in the previous five years. A longer average over the whole history would put future weather into past rows.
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

The 3 Bcf limit comes from the data. Of 884 weekly changes up to December 11, 2026, two miss by 3 Bcf (weeks ending December 23, 2011 and July 26, 2013) and none by more. EIA rounds every number separately, so a 2 Bcf limit would fail those two weeks without any real error.

The net change in the reconciliation comes from the regions because a change computed from the total itself would always add up.

### Why December 11, 2026 is 6.3% here and 6.2% in EIA's report

| Lower 48, week ending December 11, 2026 | Basis | EIA's report |
|---|---|---|
| Level | 3,756 Bcf | 3,756 Bcf |
| Same date in 2025 | 3,593 Bcf | 3,603 Bcf |
| 5-year average | 3,535 Bcf | 3,537 Bcf |
| Above average | 221 Bcf, 6.3% | 219 Bcf, 6.2% |

The method is the same, but one year of data differs. EIA has lowered its December 2025 levels since first publishing them (December 5 from 3,746 to 3,735, December 12 from 3,579 to 3,569), all in the Mountain region. Its API gives the lowered levels, while the comparison in its report matches the first ones. Putting the first published levels into Basis gives EIA's numbers exactly, and a test does this. Basis keeps the API's current levels.

### Dates

Each row has `period_end`, the day the number describes, and `release_date`, the day it became public. The sources do not send a release date, so `src/basis/release_dates.py` derives it, and `release_date_rule` names the rule used. Where a rule has to guess, it guesses late.

- **Storage:** the Thursday after the week ends, with the exceptions on [EIA's schedule](https://ir.eia.gov/ngs/schedule.html) for 2025 to 2027. For older weeks with a Tuesday to Thursday federal holiday it uses Friday.
- **Regional storage before November 2015:** November 16, 2015, when EIA [switched to these five regions](https://ir.eia.gov/ngs/faqregions.html) and rebuilt their history.
- **Henry Hub:** the next Wednesday, when EIA updates the series, or Friday after a Monday to Wednesday holiday.
- **Weather:** 7 days later, because ERA5 arrives about 5 days late.
- **Revised numbers:** the day we first downloaded the new value, if that is later.
- **Weekly tables:** the latest release date among everything in the row, including earlier years.

### Known limits

- EIA sends today's version of each number, which can include corrections made after the first release. **The backtest will have this limit:** for weeks before the first download on December 22, 2026, it sees the revised level, not the one traders saw that day. From the first download on, `data/bronze/` is append-only: a revision is saved as a new file next to the original. For example, for the week ending March 20, 2026, EIA first published 1,829 Bcf for the Lower 48 and now gives 1,818.
- One-off changes to the release schedule before 2025 are not included.
- The Henry Hub rule assumes that EIA's current weekly update pattern also held in earlier years.
- Henry Hub has no rows for weekends and holidays, and none are filled in. A trading day that EIA lists without a price is stored without one.
- City weights are 2020 Census metro populations. Population is a simple stand-in for gas demand, and six cities do not cover the whole country.
- ERA5 is a weather model's estimate for an area about 25 km wide, so it will not match a city's weather station exactly.
- Open-Meteo sets day boundaries without adjusting for daylight saving changes, so a day can be off by an hour.

## Open the dashboard

```bash
streamlit run dashboard/app.py
```

It opens at http://localhost:8501. Press Control-C in the terminal to stop it. It reads the gold tables on every page load, so after building new tables, refresh the page.

| Tab | Shows |
|---|---|
| This week | Lower 48 level, gap to the 5-year average, net change and price, then every region |
| Storage | One region's past 52 weeks against last year and the 5-year range (Bcf) |
| Weather | Weekly net change (Bcf) with heating and cooling degree days (°F) |
| Price | Henry Hub weekly average ($/MMBtu) against the storage surplus or deficit (Bcf), one dot per week since 2015 |

- **Each number belongs to the week on the page.** Storage can come out a day before the weather for the same week. The cards then show the new storage week, and the Weather and Price tabs stay on the week before. If a week's price is not out, its card says so instead of showing an older price.
- **"This year" is the past 52 weeks,** not January to December, so the chart is never nearly empty in January.
- **Bcf and degree days share one axis.** With two axes, either one could be stretched until the lines seem to match.
- **A warning appears** when a newer storage report is out and has not been downloaded.

Screenshots from December 22, 2026:

![This week tab: four cards for the Lower 48 and a table of every region](docs/screenshots/this_week.png)

![Storage tab: South Central storage against last year and the 5-year range](docs/screenshots/storage.png)

![Weather tab: weekly net change as bars with degree days as lines](docs/screenshots/weather.png)

![Price tab: Henry Hub price against the storage surplus or deficit](docs/screenshots/price.png)

`src/basis/charts.py` prepares the numbers and charts, and `dashboard/app.py` arranges them on the page.

Weather data by [Open-Meteo](https://open-meteo.com), based on ERA5, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Degree days are computed from it.
