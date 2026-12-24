# Basis

[![Tests](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

**A dashboard, forecast and AI assistant for the U.S. natural gas market, built on free public data.**

**[Open the live dashboard](https://basisnatural.streamlit.app)**. It updates every week. If it is asleep, click the button to wake it.

The U.S. stores natural gas underground in summer and burns it in winter. Every week the government reports how much is left, and that number can move the price of gas. Basis collects those reports along with prices and weather, checks them, forecasts the next report, and answers questions about them in plain English.

![Dashboard: gas in storage, the gap to the 5-year average, the weekly change and the price, then every region](docs/screenshots/this_week.png)

*Data through the week ending December 11, 2026. Bcf is a billion cubic feet. Henry Hub is the U.S. benchmark price.*

## At a glance

| Part | Result |
|---|---|
| Data pipeline | 46,750 records of storage, prices and weather since 2010. 9 of 9 data quality checks pass |
| Forecast | 578 weekly tests, each using only data that was public at the time. The model barely beats a simple 5-year average: an average miss of 29.5 Bcf against 30.5 |
| Excel model | Renting a made-up 10 Bcf storage site at average past prices loses $8.0 million. Winter gas must cost $0.83 per MMBtu more than summer gas to break even |
| AI assistant | 30 of 30 test questions right after fixes, 28 before. The fixes were tested on the same questions, so expect less on new ones |
| Tests | 276 automated tests on every pull request, all offline |

Every number on this page comes from [METRICS.md](METRICS.md), which lists the command behind it.

**Built with** Python, pandas, PySpark, DuckDB, Parquet, scikit-learn, Streamlit, Altair, openpyxl, pytest and GitHub Actions.

## How it fits together

```mermaid
flowchart TD
    EIA[EIA: storage and prices] --> B
    WX[Open-Meteo: weather] --> B
    B[Bronze: raw downloads, never changed] --> S[Silver: typed, newest version of each number]
    S --> G[Gold: one row per week]
    G --> Q[Quality checks]
    B --> F[Forecast and backtest]
    S --> X[Excel storage model]
    G --> D[Streamlit dashboard]
    F --> D
    G --> A[AI assistant]
    F --> A
    X --> D
```

Every Thursday and Friday, GitHub Actions downloads the new report, runs the quality checks, and updates the data behind the dashboard. If a check fails, the old data stays. [How the refresh works](docs/data.md#the-weekly-refresh)

The forecast starts from the raw layer because it needs the figures as first published, before corrections. Every record keeps two dates: the day it describes and the day it became public. That is what lets the backtest hide everything a forecaster could not have known. The core tables are also written in PySpark for [Databricks](notebooks/databricks_pipeline.py), and a test checks that both versions give the same values.

## Data

| Source | What Basis uses |
|---|---|
| [EIA Weekly Natural Gas Storage Report](https://ir.eia.gov/ngs/ngs.html) | Gas in storage each week for the Lower 48 states and five regions |
| [EIA original estimates](https://ir.eia.gov/ngs/revisions.html) | The same figures as first published, before corrections |
| [EIA Henry Hub spot price](https://www.eia.gov/dnav/ng/hist/rngwhhdD.htm) | The benchmark gas price each trading day |
| [Open-Meteo](https://open-meteo.com), based on ERA5 | Daily temperatures in six large cities, turned into heating and cooling degree days |

EIA is the U.S. Energy Information Administration. The dataset is small on purpose: these are the few series that matter for this question. [How the data is cleaned, dated and checked](docs/data.md)

## Forecast

The target is how much gas goes into or out of storage each week. For every week since November 2015, the code goes back in time, trains only on what was public, predicts, and moves on.

| Forecast | Average miss (Bcf) | Heating season | Injection season |
|---|---|---|---|
| Baseline: 5-year average change | 30.5 | 48.0 | 17.8 |
| Baseline: same as last week | 34.5 | 56.4 | 18.7 |
| Ridge regression | 29.5 | 46.9 | 17.0 |
| Gradient boosting | 29.1 | 47.6 | 15.8 |
| *Ridge, told the week's actual weather* | *17.0* | *20.8* | *14.3* |
| *Boosting, told the week's actual weather* | *15.6* | *19.9* | *12.5* |

- **The model has little edge over the average.** Ridge is 1 Bcf better, was closer in 52% of weeks, and loses in 5 of the 12 calendar years.
- **Weather is the missing piece.** The rows in italics know the week's real weather, which nobody has in advance. They show what a perfect weather forecast would be worth, not a result to expect.
- **The first live forecast lost to the average.** On December 22, 2026, ridge predicted -63 Bcf for the week ending December 18, and the 5-year average said -109. EIA reported -101 the next day.

The other model rows assume the weather of the previous five years, on average.

[Method, all scores and limits](docs/forecast.md)

![Forecast tab: next week's forecast, a year of past forecasts against what happened, and the scores](docs/screenshots/forecast.png)

## Excel storage model

[`storage_valuation.xlsx`](models_excel/storage_valuation.xlsx) asks what a year of gas storage is worth: buy in summer, store, sell in winter. Change a shaded input and the monthly schedule, the cash flows, the net present value (NPV) and the sensitivity table all update.

With the starting inputs, NPV is -$8.0 million. Over 16 storage years, summer and winter gas cost the same on average, so there was no price gap to pay the rent with. Only 4 of the 16 years made money. The site is made up, and the prices are past spot prices, not futures a trader could have locked in.

[How it works and its limits](docs/storage-model.md)

## AI assistant

```bash
python -m basis.agent "How much gas is in storage?"
```

It answers only from the project's own tables, and shows its source, SQL, model and time with every answer.

- **Tools:** a language model picks from three: read-only SQL, the forecast, and charts.
- **Citations checked by code:** every line with a number must cite a table and week, and code confirms the number is there. If a second try also fails, the answer is not shown.
- **Routing:** simple lookups go to a small, cheap model and harder questions to a stronger one.
- **Cache:** a reworded question can reuse an earlier answer, but only if its regions, dates and numbers match.
- **Free to run:** it uses Google Gemini's free plan. Any OpenAI-compatible provider works.

| Scorecard, 30 questions with known answers | Before fixes | After |
|---|---|---|
| Completely right | 28 of 30 | 30 of 30 |
| Declined the 5 questions the data cannot answer | 5 of 5 | 5 of 5 |
| Reworded repeats answered from the cache | 3 of 8 | 6 of 8 |
| Average time per new answer | 11.7 seconds | 13.2 seconds |
| Average cost per new answer, at paid prices | $0.00156 | $0.00277 |
| Average time of a cached answer | 0.2 seconds | 0.2 seconds |

Read the score with care. The fixes were tuned on the same 30 questions, and one or two right answers can be chance. The free plan's strong model answered only 2 of the 10 hard questions in the two runs, so this does not show that routing gives better answers.

[Design, guardrails and scoring](docs/assistant.md)

## Run it

You need Python 3.11 or newer and a free [EIA API key](https://www.eia.gov/opendata/).

```bash
git clone https://github.com/muhammad-rizvi/basis-natural-gas
cd basis-natural-gas
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
```

On Windows, activate with `.venv\Scripts\activate`. To look around, run `streamlit run dashboard/app.py` now: it opens with the data published in this repository.

To download the data yourself, put your key in `.env`, which git ignores, and run:

```bash
python -m basis.ingest_eia
python -m basis.ingest_weather
python -m basis.ingest_originals
python -m basis.transforms
python -m basis.quality
python -m basis.forecast
streamlit run dashboard/app.py
```

The assistant also needs a free Google key: [set it up](docs/assistant.md#set-it-up-for-free).

**Tests** need no key and no internet: run `pytest`. The Databricks test is skipped without Java 17 and `python -m pip install -e ".[dev,spark]"`, and the Excel tests without LibreOffice. GitHub Actions runs them all.

## Limits

- **No weather forecast yet.** That is where most of the possible improvement is.
- **Exports and production are not modeled,** although both grew a lot in these years.
- **Six cities stand in for the whole country's weather.**
- **EIA corrects old figures.** The backtest uses the originals from June 2015 on, and today's version before that.
- **30 questions is a small test** for an assistant, and the number check cannot catch a right number with a wrong description.

## What I learned

- **A simple baseline is hard to beat.** Without one, a miss of 29.5 Bcf looks like a result. Next to 30.5, it says that the model needs better information, not more complexity.
- **The date a number became public matters as much as the number.** Using a figure a few days early, or a later correction of it, makes a backtest look better than it was.
- **Check the source, not only the code.** EIA's spreadsheet of Henry Hub prices leaves out 14 trading days in 2011 that its API has. Comparing the two found it.
- **An AI assistant needs tests like any other code.** Code that checks each citation catches wrong numbers. It does not catch a wrong explanation, so someone still has to read the answers.

## More detail

[Data](docs/data.md) · [Forecast](docs/forecast.md) · [Excel model](docs/storage-model.md) · [Assistant](docs/assistant.md) · [Dashboard](docs/dashboard.md) · [Every number and its command](METRICS.md)

Weather data by [Open-Meteo](https://open-meteo.com), based on ERA5, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Degree days are computed from it.

The code is under the [MIT license](LICENSE).
