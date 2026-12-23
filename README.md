# Basis

A natural gas market dashboard and forecast built on public EIA and weather data.

Work in progress. So far this repository downloads the raw data, builds clean weekly tables from it, checks them, forecasts the next storage report, and shows it all in a dashboard. An Excel model then puts a dollar value on storing gas from summer to winter. An AI assistant answers questions from the same tables in the terminal.

## Setup

Requires Python 3.11 or newer. Developed on 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
pytest
```

The tests run offline and need no API key. One test compares the Databricks notebook with the pandas code. It is skipped unless you install Java 17 or newer and run `python -m pip install -e ".[dev,spark]"`. CI always runs it. The tests that recalculate the Excel model are skipped unless LibreOffice is installed. CI runs those too.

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

- EIA's API sends today's version of each number, which can include corrections made after the first release. The weekly tables and most of the dashboard use that version. The backtest replaces it with EIA's original figures, as [described below](#limits-of-the-backtest). From the first download on December 22, 2026, `data/bronze/` is append-only: a revision is saved as a new file next to the original. For example, for the week ending March 20, 2026, EIA first published 1,829 Bcf for the Lower 48 and now gives 1,818.
- One-off changes to the release schedule before 2025 are not included.
- The Henry Hub rule assumes that EIA's current weekly update pattern also held in earlier years.
- Henry Hub has no rows for weekends and holidays, and none are filled in. A trading day that EIA lists without a price is stored without one.
- City weights are 2020 Census metro populations. Population is a simple stand-in for gas demand, and six cities do not cover the whole country.
- ERA5 is a weather model's estimate for an area about 25 km wide, so it will not match a city's weather station exactly.
- Open-Meteo sets day boundaries without adjusting for daylight saving changes, so a day can be off by an hour.

## Forecast the next storage report

```bash
python -m basis.forecast
```

This tests the forecast on every week since November 2015, prints the scores, forecasts the next report, and saves both to `data/gold/`. It takes a minute or two.

The target is the weekly net change in Lower 48 storage: positive when gas goes in, negative when it comes out.

| Forecast | How it works |
|---|---|
| 5-year average change (baseline) | The average change in the same calendar week of the previous five years |
| Same as last week (baseline) | Repeats the newest published change |
| Ridge | Linear regression that keeps its weights small |
| Boosting | Many small decision trees, each correcting the ones before it |

Both models use the week's heating and cooling degree days, the storage level before the week, the previous week's change, and the time of year. Their settings were fixed before testing and never tuned on the results.

### Walk-forward backtest

For each week, the code goes back to the day after the previous storage report. It keeps only the numbers released before that day, trains on them, predicts the week, and moves on to the next one. That gives 578 forecasts, each made without seeing its own future.

- **Hidden, not just avoided:** the later rows are removed before any feature is computed. A test replaces everything released later with nonsense and checks that no forecast moves.
- **Training stops two weeks before the target.** The storage report for the week in between is out, but its weather is not.
- **Scaling** is learned again each week, from the training rows only.
- **Corrected numbers** are seen as first published until the correction came out. Forecasts are scored against the change EIA first published.
- **Weeks before November 20, 2015** are used only for training. EIA switched to today's five regions that month.

### Results

Average miss (MAE) and root mean squared error (RMSE, which punishes big misses more), in Bcf. Lower is better. Weeks ending November 20, 2015 to December 11, 2026.

| Forecast | All 578 weeks, MAE | RMSE | Heating season, MAE | RMSE | Injection season, MAE | RMSE |
|---|---|---|---|---|---|---|
| Baseline: 5-year average change | 30.5 | 43.9 | 48.0 | 62.1 | 17.8 | 23.1 |
| Baseline: same as last week | 34.5 | 50.9 | 56.4 | 73.4 | 18.7 | 24.2 |
| Ridge, 5-year trailing normal weather | 29.5 | 42.9 | 46.9 | 60.7 | 17.0 | 22.6 |
| Boosting, 5-year trailing normal weather | 29.1 | 43.4 | 47.6 | 62.3 | 15.8 | 21.0 |
| Ridge, actual weather | 17.0 | 22.7 | 20.8 | 27.2 | 14.3 | 18.8 |
| Boosting, actual weather | 15.6 | 21.2 | 19.9 | 26.4 | 12.5 | 16.4 |

Heating season is November to March (242 weeks). Injection season is April to October (336 weeks).

- **Without knowing the week's weather, the models barely beat the 5-year average.** Ridge is better by 1 Bcf, and closer in only 52% of weeks. It loses to the average in 2015, 2018, 2020, 2025 and 2026.
- **With the week's actual weather, ridge's average miss falls by 44% against the 5-year average.** Nobody has that weather when these forecasts are made, so this shows what a perfect weather forecast would be worth. It is not a result to expect in real use.
- **Boosting beats ridge by 1.5 Bcf with actual weather** and by 0.4 without. It has the larger RMSE without actual weather.
- **The biggest misses are extreme cold.** In the week ending February 19, 2021, 338 Bcf left storage. Ridge predicted 242 even with the actual weather.

[METRICS.md](METRICS.md) has every year separately.

### Limits of the backtest

- **Weather:** the "actual weather" rows use the real weather of the week being predicted. A real forecast would use a weather forecast, which has errors, and Basis does not have one yet. The "5-year trailing normal" rows use nothing from the future.
- **EIA revisions:** the API gives corrected numbers. We add [EIA's file of original estimates](https://ir.eia.gov/ngs/revisions.html), which starts in June 2015. It shows that 69 of its 565 weeks were later corrected, by up to 14 Bcf. Three gaps remain. Levels before June 2015 are today's version. The file does not date its corrections, so we count each one as public from the next regular report. And it ends on April 10, 2026, because EIA updates it only after a correction, so we assume later weeks have none.
- **LNG exports are not modeled.** They grew a lot over these years, and so did gas production. The models see neither, only their effect on recent storage changes.
- **Reclassified gas counts as a change.** EIA sometimes relabels gas without moving it. In the week ending June 11, 2021, 51 Bcf left the total this way, so storage rose by only 16 Bcf. No forecast could see that coming, and we left the week in.
- **Weather history** is ERA5 as it stands today. The release rule assumes that it was available after 7 days in every year.

### The live forecast

The forecast for the next report uses real weather for the days that are already out, and the 5-year trailing normal for the rest. On December 22, 2026, that was 4 of 7 days, and ridge predicted -63 Bcf for the week ending December 18, against -109 for the 5-year average change. The average miss shown next to it comes from the backtest without actual weather.

## Excel model: what is a year of storage worth?

[`models_excel/storage_valuation.xlsx`](models_excel/storage_valuation.xlsx) values renting a gas storage site for one year: buy in summer, store, sell in winter. Download it and open it in Excel. It needs no Python and no key.

| Sheet | Contents |
|---|---|
| Inputs | Every number the model uses, in shaded named cells, with its source or the word "Assumption" |
| Schedule | Gas in and out each month within the site's limits, cash flows, NPV and checks |
| Results | NPV, where it comes from, the break-even price gap, and a table of NPV by price gap and site size |
| History | The same site at the real prices of every complete storage year since 2010 |
| Workings | The monthly schedule repeated for each site size, used by the table |

NPV (net present value) is all the cash of the year, valued on its first day. The formulas hold no typed-in numbers, and the table is made of ordinary formulas, so everything updates when an input changes.

### Results

For a 10 Bcf site with the starting inputs:

- **NPV is -$8.0 million.** Henry Hub averaged $3.35 per MMBtu in summer and $3.35 in winter over 16 storage years, so on average there was no price gap to earn. Most of the loss is $6.4 million of rent.
- **Winter must be $0.83 above summer to break even,** or $0.17 if the rent is already paid.
- **4 of the 16 years made money.** The best was 2024-25 at $6.1 million and the worst 2022-23 at -$45.4 million, when gas bought at $7.44 sold for $3.79.
- **In the table, NPV runs from -$11.3 million to $21.3 million.** Sites above 10.6 Bcf lose value because they cannot be emptied in one winter at the same speed.

### How it works

- **Schedule:** inject as fast as allowed from April, then withdraw as fast as allowed from November. It never buys gas that could not be sold by March.
- **Cash** is counted at the end of each month. The discount rate covers the cost of money tied up in gas, so interest is not charged twice.
- **Checks** on the Schedule sheet confirm each month that gas stays within capacity and both speed limits. NPV is also worked out a second way.
- **Tests** compare the workbook with a separate day-by-day calculation in Python, for eight sets of inputs.

### Limits of the model

- **Prices are averages of past spot prices, not futures.** A trader would lock in the winter price with futures before buying. The History sheet shows how spot prices turned out, not what a hedged trader earned.
- **The site is made up.** Its size, speeds, fee and discount rate are assumptions. The fee is the median in a [2004 FERC report](https://www.ferc.gov/sites/default/files/2020-05/20041020081349-final-gs-report.pdf), so it is old, and it is applied to every past year.
- **Only the seasonal price gap is valued.** Real storage also earns money by reacting to price moves during the year.
- **One summer price and one winter price.** Real sites also slow down as they empty, which the fixed speed limits ignore.

`python models_excel/build_storage_model.py` rebuilds the workbook from `data/silver/`, which also replaces any inputs you changed. Add `--check` to only compare its prices with your download.

## Ask Basis: the AI assistant

```bash
python -m basis.agent "How much gas is in storage?"
```

Run it without a question to ask several in a row. It answers only from the gold tables, and shows the source, the SQL, the model, the tokens and the time with every answer. It runs in the terminal for now. A page in the dashboard comes only if it passes the evaluation below.

### Set it up for free

1. Create a key at [Google AI Studio](https://aistudio.google.com/apikey). Do not link a billing account. The free plan [does not need one](https://ai.google.dev/gemini-api/docs/billing), and without one there is nothing to charge.
2. Add it to `.env` as `LLM_API_KEY=...`.
3. Run `python -m basis.agent --check`, which sends one tiny request to each model.

Google may use questions sent on the free plan [to improve its products](https://ai.google.dev/gemini-api/terms), so do not type anything private. Any other OpenAI-compatible provider works by changing the settings in `.env`.

### How it works

```mermaid
flowchart LR
    Q[Question] --> C{Asked before?}
    C -- yes --> A[Answer with sources]
    C -- no --> R{Simple or hard?}
    R -- simple --> S[Small model]
    R -- hard --> F[Strong model]
    S --> L[Tool loop]
    F --> L
    L <--> T[SQL, forecast, chart]
    L --> G{Numbers match the data?}
    G -- yes --> A
    G -- no, once --> L
    G -- still no --> W[Not shown]
```

| Part | File in `src/basis/agent/` | What it does |
|---|---|---|
| Loop | `assistant.py`, `run_loop` | Sends the question to the model, runs the tools it asks for, sends back the results, and repeats until there is an answer. At most 8 rounds and 60 seconds for each model |
| Tools | `tools.py` | `query_gold_sql`, `get_forecast` and `make_chart`. The model can ask for nothing else |
| Guardrails | `guardrails.py` | Compares every number in the answer with the rows it cites |
| Router | `router.py` | Sends questions that ask why, have two parts or compare regions to the strong model, and the rest to the small one |
| Cache | `cache.py` | Reuses the answer to a question that means the same |
| API client | `client.py` | Calls the provider, and waits when a limit resets within a minute |

- **SQL is read-only in layers.** Only one `SELECT` is accepted, only on the four weekly tables. It runs on a copy in memory, in a read-only transaction, without access to files or the network. It stops after 5 seconds and returns at most 60 rows.
- **Citations are checked by code, not by trust.** Each line with a number needs a citation such as `[storage_weekly, 2026-12-11]`, and the number must be in a row from that table and week. A wrong answer goes back to the model once. If it is still wrong, it is not shown.
- **Routing uses rules, not a model.** A rule is free and easy to explain, and the free plan allows only about 20 strong-model requests a day. When those run out, or the strong model is overloaded or too slow, the small model answers and a note says so.
- **Similar is not the same.** "Storage in the East" and "storage in the Midwest" look almost identical to an embedding. The cache reuses an answer only if the regions, states, numbers, months and words like highest or lowest also match.
- **New data empties the cache,** because each saved answer belongs to one version of the tables.
- **Old data is flagged by code.** The note about a newer report does not depend on the model remembering it.

Every request is logged in `data/agent/requests.jsonl`, which git ignores. The log includes each tool call and each rejected answer, so a failure can be explained. The cost shown is what the tokens would cost on Google's paid plan. The free plan charges nothing.

### Limits of the assistant

- **The offline tests do not score it.** They use a scripted stand-in for the model, so they prove that the code around it works, not that its answers are good. The evaluation below does that.
- **The check covers numbers, not meaning.** It cannot catch a real number with the wrong description, a number written as a word, or a number the model typed into its own SQL. The SQL is printed for that reason.
- **The cache's similarity limit (0.88) rests on little evidence.** It was set from one evaluation run. "How much gas is in storage in Texas?" scored 0.871 against the national question, close to the limit, so states and words about the future must also match.
- **It does not remember the conversation.** Each question stands alone.

## Score the assistant

```bash
python -m basis.agent.evals --name before
```

It asks 30 questions with known answers, 5 of which must be declined, and then 8 of them again in other words to test the cache. The scorecard is printed, and every answer is written next to the expected one in `data/agent/evals/before/report.md`.

- **The expected answers are computed, not typed in.** `eval_questions.py` works them out with pandas from the gold tables. Each run keeps its own copy of the tables, so new data cannot change the questions halfway.
- **A run can stop and carry on.** When the free plan's limit is used up, run the same command later. Finished questions are not asked again, and a wrong answer counts as finished, so running twice cannot improve the score.
- **Scoring uses rules, not a model.** `eval_scoring.py` looks for the right number, unit and direction, a citation of the right table and week, and a refusal where one is due. The question that asks why storage changed also fails if the answer claims a cause.
- **The scorecard says which model answered,** because the small model takes over when the strong one is overloaded.
- `--name after --data-from before` scores a changed assistant on the same data as the earlier run.
- `--save` adds the scorecard to `METRICS.md`. A finished run can be scored again without a key.

Results on 2026-12-23, on the same data (details, and what got worse, in [METRICS.md](METRICS.md)):

| What | Before the fixes | After |
|---|---|---|
| Completely right | 28 of 30 | 30 of 30 |
| Declined when it should | 5 of 5 | 5 of 5 |
| Reworded repeats answered from the cache | 3 of 8 | 6 of 8 |
| Average time per new answer | 11.7 seconds | 13.2 seconds |

The fixes were made after seeing the first run, so 30 of 30 overstates how it would do on new questions. The strong model answered only 2 of the 10 hard questions in the two runs, so these scores are mostly the small model's.

What the score cannot tell:

- **30 questions is a small test.** A difference of one or two between runs can be chance, because a model does not answer the same way every time.
- **The rules can misread an unusual phrasing,** in either direction. That is why the report shows every answer.

## Open the dashboard

```bash
streamlit run dashboard/app.py
```

It opens at http://localhost:8501. Press Control-C in the terminal to stop it. It reads the gold tables on every page load, so after building new tables, refresh the page. The Forecast tab needs `python -m basis.forecast` first.

| Tab | Shows |
|---|---|
| This week | Lower 48 level, gap to the 5-year average, net change and price, then every region |
| Storage | One region's past 52 weeks against last year and the 5-year range (Bcf) |
| Weather | Weekly net change (Bcf) with heating and cooling degree days (°F) |
| Forecast | The next report's forecast, past forecasts against what happened, and the average miss (Bcf) |
| Price | Henry Hub weekly average ($/MMBtu) against the storage surplus or deficit (Bcf), one dot per week since 2015 |

- **Each number belongs to the week on the page.** Storage can come out a day before the weather for the same week. The cards then show the new storage week, and the Weather and Price tabs stay on the week before. If a week's price is not out, its card says so instead of showing an older price.
- **"This year" is the past 52 weeks,** not January to December, so the chart is never nearly empty in January.
- **Bcf and degree days share one axis.** With two axes, either one could be stretched until the lines seem to match.
- **A warning appears** when a newer storage report is out and has not been downloaded.

Screenshots from December 22, 2026:

![This week tab: four cards for the Lower 48 and a table of every region](docs/screenshots/this_week.png)

![Storage tab: South Central storage against last year and the 5-year range](docs/screenshots/storage.png)

![Weather tab: weekly net change as bars with degree days as lines](docs/screenshots/weather.png)

![Forecast tab: next week's forecast, past forecasts against actual changes, and scores](docs/screenshots/forecast.png)

![Price tab: Henry Hub price against the storage surplus or deficit](docs/screenshots/price.png)

`src/basis/charts.py` prepares the numbers and charts, and `dashboard/app.py` arranges them on the page.

Weather data by [Open-Meteo](https://open-meteo.com), based on ERA5, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Degree days are computed from it.
