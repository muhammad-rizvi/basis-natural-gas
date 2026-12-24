# Metrics log

Every number here must be reproducible with the command next to it. Row counts grow as new data is released.

## Data volume

Measured on 2026-12-22, on Muhammad's Mac: 46,750 records in total.

| Dataset | Records | Coverage | Dates | Command |
|---|---|---|---|---|
| Weekly gas storage | 5,310 | Lower 48 and 5 regions, 885 weeks each | 2010-01-01 to 2026-12-11 | `python -m basis.ingest_eia` |
| Daily Henry Hub price | 4,282, of which 1 has no price | 1 series, trading days only | 2010-01-04 to 2026-12-15 | `python -m basis.ingest_eia` |
| Daily weather | 37,158 | 6 cities, 6,193 days each | 2010-01-01 to 2026-12-15 | `python -m basis.ingest_weather` |

Running each command a second time added 0 rows.

## Weekly tables and data quality

Measured on 2026-12-22 from the download above. Commands: `python -m basis.transforms`, then `python -m basis.quality`.

| What | Result |
|---|---|
| Weekly storage table | 5,310 rows: 6 series, 885 weeks |
| Joined weekly table | 5,304 rows: 6 series, 884 weeks |
| Quality checks passed | 9 of 9 |
| Largest gap between the five regions and the Lower 48 | 2 Bcf in 885 weeks |
| Largest gap in last week plus net change | 3 Bcf in 884 weeks |
| Prices on market holidays, left out of weekly averages | 29 |

The 3 Bcf tolerance for net change was set after seeing the data: a 2 Bcf limit would fail 2 of the 884 weeks because of rounding.

Checked against EIA's report for the week ending March 20, 2026: the year-ago level and 5-year average match for the Lower 48 and all five regions after rounding. The levels match except for the Lower 48 and Mountain, which EIA has since revised down by 11 Bcf.

Checked against EIA's report for the week ending December 11, 2026: the Lower 48 level matches at 3,756 Bcf. Basis puts it 6.3% above the 5-year average and EIA 6.2%, because EIA's API has lowered the December 2025 levels since they were first published. With the first published levels, Basis also gives 6.2%. Command: `pytest -k december_11`.

## Storage forecast

Measured on 2026-12-22 from the download above plus 3,390 original storage figures (`python -m basis.ingest_originals`, 565 weeks, 2015-06-19 to 2026-04-10). Command: `python -m basis.forecast`. It prints every number below except the share of weeks. A later download adds weeks, so the scores will move a little.

578 walk-forward forecasts of the Lower 48 weekly net change, weeks ending 2015-11-20 to 2026-12-11. All numbers are in Bcf.

| Forecast | MAE | RMSE | MAE, Nov-Mar (242) | RMSE, Nov-Mar | MAE, Apr-Oct (336) | RMSE, Apr-Oct |
|---|---|---|---|---|---|---|
| Baseline: 5-year average change | 30.5 | 43.9 | 48.0 | 62.1 | 17.8 | 23.1 |
| Baseline: same as last week | 34.5 | 50.9 | 56.4 | 73.4 | 18.7 | 24.2 |
| Ridge, 5-year trailing normal weather | 29.5 | 42.9 | 46.9 | 60.7 | 17.0 | 22.6 |
| Boosting, 5-year trailing normal weather | 29.1 | 43.4 | 47.6 | 62.3 | 15.8 | 21.0 |
| Ridge, actual weather (not available in advance) | 17.0 | 22.7 | 20.8 | 27.2 | 14.3 | 18.8 |
| Boosting, actual weather (not available in advance) | 15.6 | 21.2 | 19.9 | 26.4 | 12.5 | 16.4 |

"Actual weather" uses the real weather of the predicted week. It measures the value of a perfect weather forecast and must not be quoted without saying so. The rows with the 5-year trailing normal use only what was public.

Ridge without actual weather was closer than the 5-year average change in 52% of weeks. Its MAE is 3% lower. With actual weather it is 44% lower.

MAE by calendar year:

| Year | 5-year average | Last week | Ridge, 5-year trailing normal | Boosting, 5-year trailing normal | Ridge, actual | Boosting, actual |
|---|---|---|---|---|---|---|
| 2015 | 45.6 | 26.8 | 45.9 | 44.2 | 12.3 | 22.4 |
| 2016 | 33.5 | 30.9 | 29.1 | 29.0 | 14.7 | 13.1 |
| 2017 | 31.4 | 38.5 | 30.5 | 31.4 | 15.8 | 18.5 |
| 2018 | 28.1 | 38.2 | 32.0 | 31.4 | 19.7 | 18.3 |
| 2019 | 30.4 | 33.8 | 26.8 | 26.0 | 15.0 | 14.5 |
| 2020 | 24.8 | 28.5 | 25.2 | 26.3 | 19.8 | 16.7 |
| 2021 | 29.6 | 36.6 | 28.1 | 28.7 | 17.1 | 16.6 |
| 2022 | 30.6 | 31.6 | 28.8 | 29.4 | 16.1 | 16.2 |
| 2023 | 30.3 | 32.7 | 27.0 | 27.0 | 15.1 | 12.9 |
| 2024 | 34.0 | 33.8 | 30.1 | 29.8 | 20.0 | 16.0 |
| 2025 | 33.2 | 41.8 | 36.4 | 32.2 | 20.0 | 16.1 |
| 2026 | 27.1 | 33.9 | 28.6 | 27.0 | 14.6 | 11.7 |

2015 covers only its last 6 weeks.

EIA later corrected 69 of the 565 original weeks. Without the original figures, the MAE of the 5-year average, ridge with the 5-year trailing normal, and ridge with actual weather was 30.4, 29.4 and 17.0. So the revisions hardly change the scores.

### Live forecasts

Made before EIA's report came out, with `python -m basis.forecast`, and compared with the [report](https://ir.eia.gov/ngs/ngs.html) afterwards. All numbers are in Bcf.

| Week ending | Forecast made | Ridge | 5-year average change | EIA reported | Ridge missed by | 5-year average missed by |
|---|---|---|---|---|---|---|
| 2026-12-18 | 2026-12-22 | -63 | -109 | -101 (2026-12-23) | 38 | **8, better** |

Real weather was known for 4 of the week's 7 days. One week is far too few to judge either forecast.

## Excel storage model

Measured on 2026-12-22 at the starting inputs in `models_excel/storage_valuation.xlsx`: 10 Bcf, $3.35 per MMBtu in summer and winter, $0.64 per MMBtu fee, 8% discount rate. The site is made up and most of its inputs are assumptions, so these are results of a model, not of a real trade.

| What | Result | Cell |
|---|---|---|
| NPV | -$8.04 million | Results C5 |
| Price gap needed to break even | $0.83 per MMBtu | Results C15 |
| The same with the fee already paid | $0.17 per MMBtu | Results C16 |
| NPV range in the table (gap $0.00 to $3.00, 5 to 15 Bcf) | -$11.32 to $21.32 million | Results D25:H31 |
| Average summer to winter price gap, 16 storage years, 2010-11 to 2025-26 | $0.00 per MMBtu | History Q22 |
| Middle (median) price gap | $0.22 per MMBtu | History Q23 |
| Years with a positive NPV | 4 of 16 | History Q26 |
| Best and worst year | $6.12 million (2024-25), -$45.43 million (2022-23) | History R24, R25 |

The prices come from EIA's [bulk download](https://www.eia.gov/opendata/) of its API data, series RNGWHHD, which has the same 4,282 records, 1 blank price and 29 holiday copies as the download above. EIA's spreadsheet of the series (`RNGWHHDd.xls`) leaves out 14 trading days in 2011, so it is not used. To compare the workbook with your own download: `python models_excel/build_storage_model.py --check`. To check the results against a separate calculation: `pytest tests/test_storage_model.py`, which needs LibreOffice.

## AI assistant

Measured on 2026-12-23, on Muhammad's Mac, with data through the week ending 2026-12-11. The same 30 questions were asked before and after the fixes, on the same copy of the data and with the same scoring rules. Commands: `python -m basis.agent.evals --name before`, then `python -m basis.agent.evals --name after --data-from before`. A model does not answer the same way every time, so a new run can score a little differently.

| What | Before | After |
|---|---|---|
| Completely right | 28 of 30 | 30 of 30 |
| Numbers right | 23 of 25 | 25 of 25 |
| Citations right | 24 of 25 | 25 of 25 |
| Right region named, or no cause claimed, where tested | 4 of 4 | 4 of 4 |
| Declined when it should | 5 of 5 | 5 of 5 |
| Declined when it should not | 1 of 25 | 0 of 25 |
| Reworded repeats answered from the cache | 3 of 8 | 6 of 8 |
| Reworded repeats completely right | 8 of 8 | 8 of 8 |
| Different question wrongly answered from the cache | 0 of 30 | 0 of 30 |
| Says "normal weather" or "below normal" instead of "5-year trailing normal" (not in the score) | 1 of 30 | **2 of 30, worse** |
| Average time per new answer | 11.7 seconds | **13.2 seconds, worse** |
| Slowest new answer | 66.0 seconds | 63.1 seconds |
| Average cost per new answer, at paid-plan prices (the free plan charges nothing) | $0.00156 | **$0.00277, worse** |
| Average time of a cached answer | 0.2 seconds | 0.2 seconds |

Which model answered, and how many were completely right:

| Answered by | Before | After |
|---|---|---|
| Small model, simple questions | 24 of 25 | 25 of 25 |
| Strong model, hard questions | none answered | 2 of 2 |
| Small model, taking over hard questions | 4 of 5 | 3 of 3 |

How to read this:

- **30 of 30 overstates how it does on new questions.** The instructions and the cache limit were changed after seeing the first run, and then tested on the same questions.
- **Two more right answers can be chance.** "Why did storage fall in the newest week?" failed on 2026-12-22 and passed in the "before" run, with the same instructions.
- **One of the two gains is not shown to come from the fix.** The sum of Mountain and Pacific was declined by the small model before, and answered by the strong model after.
- **Sending hard questions to the strong model is not shown to help.** On the free plan it answered 2 of 10, because it was too slow or its limit was used up. The small model got 7 of the other 8 right.
- **The scoring has blind spots.** Reading the "before" answers by hand found two problems that it missed: "30 below normal", and an average over past winters described as "this season so far".
- **One change came after the "after" run and is not in these scores:** the forecast tool no longer has `normal_weather` in the names of its numbers, which the assistant had repeated as "normal weather".

## Tests

Measured on 2026-12-24 in GitHub Actions, on Python 3.11 and 3.12: 277 passed, none skipped. Command: `pytest`. On a computer without PySpark and Java, 276 pass and the Databricks test is skipped. The Excel tests also need LibreOffice.
