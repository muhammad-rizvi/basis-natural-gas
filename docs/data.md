# Data: sources, tables and checks

How Basis downloads, cleans and checks its data. Set the project up first, as described in the [README](../README.md#run-it).

## Find the EIA series

With your EIA key in `.env`, run:

```bash
python -m basis.discover_eia
```

It prints the matching storage and Henry Hub series and saves nothing.

## Download the data

```bash
python -m basis.ingest_eia
python -m basis.ingest_weather
python -m basis.ingest_originals
```

The files go to `data/bronze/`, which git ignores. Running a command again adds only new or revised rows.

| Folder | Contents | One row per |
|---|---|---|
| `eia_storage` | Working gas in storage, Lower 48 and five regions (Bcf) | series and week |
| `eia_storage_originals` | The same levels as EIA first published them, since June 2015 (Bcf) | series and week |
| `eia_henry_hub` | Henry Hub spot price ($/MMBtu) | trading day |
| `weather` | High, low, heating and cooling degree days (°F, base 65) | city and day |

`src/basis/config.py` is the data dictionary: each EIA series with its name, unit, frequency and source route, plus the cities.

Later weather runs ask only for the last 120 days before the newest stored day, because Open-Meteo's free limit counts days.

## The weekly refresh

`.github/workflows/refresh.yml` runs these commands on GitHub every Thursday and Friday afternoon and saves the result in `published/`, which the public app reads. Your own files in `data/` are never touched.

- **Two days, for two reasons.** EIA's report comes out on Thursday, and the weather for the same week is complete on Friday. Friday also catches a report that a holiday moved by a day.
- **The quality checks are a gate.** If one fails, nothing is saved and the app keeps the last good data. It then warns that a newer report is out, and GitHub emails the owner.
- **Weather may fail without stopping the storage report.** Open-Meteo sometimes refuses GitHub's shared computers. After 14 days without weather, the freshness check fails. To fill the gap from your own computer:

```bash
git pull
BASIS_DATA_DIR=published python -m basis.ingest_weather
BASIS_DATA_DIR=published python -m basis.transforms
BASIS_DATA_DIR=published python -m basis.quality
BASIS_DATA_DIR=published python -m basis.forecast
git add published
git commit -m "data: add missing weather"
git push
```

- **It needs one secret.** On GitHub, under Settings, Secrets and variables, Actions, add `EIA_API_KEY`. The Actions page has a "Run workflow" button to start it by hand.
- **Each forecast stays in the git history,** dated before the report it predicts.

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

- EIA's API sends today's version of each number, which can include corrections made after the first release. The weekly tables and most of the dashboard use that version. The backtest replaces it with EIA's original figures, as [described here](forecast.md#limits-of-the-backtest). From the first download on December 22, 2026, `data/bronze/` is append-only: a revision is saved as a new file next to the original. For example, for the week ending March 20, 2026, EIA first published 1,829 Bcf for the Lower 48 and now gives 1,818.
- One-off changes to the release schedule before 2025 are not included.
- The Henry Hub rule assumes that EIA's current weekly update pattern also held in earlier years.
- Henry Hub has no rows for weekends and holidays, and none are filled in. A trading day that EIA lists without a price is stored without one.
- City weights are 2020 Census metro populations. Population is a simple stand-in for gas demand, and six cities do not cover the whole country.
- ERA5 is a weather model's estimate for an area about 25 km wide, so it will not match a city's weather station exactly.
- Open-Meteo sets day boundaries without adjusting for daylight saving changes, so a day can be off by an hour.
