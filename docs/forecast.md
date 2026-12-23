# Forecast the next storage report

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

## Walk-forward backtest

For each week, the code goes back to the day after the previous storage report. It keeps only the numbers released before that day, trains on them, predicts the week, and moves on to the next one. That gives 578 forecasts, each made without seeing its own future.

- **Hidden, not just avoided:** the later rows are removed before any feature is computed. A test replaces everything released later with nonsense and checks that no forecast moves.
- **Training stops two weeks before the target.** The storage report for the week in between is out, but its weather is not.
- **Scaling** is learned again each week, from the training rows only.
- **Corrected numbers** are seen as first published until the correction came out. Forecasts are scored against the change EIA first published.
- **Weeks before November 20, 2015** are used only for training. EIA switched to today's five regions that month.

## Results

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

[METRICS.md](../METRICS.md) has every year separately.

## Limits of the backtest

- **Weather:** the "actual weather" rows use the real weather of the week being predicted. A real forecast would use a weather forecast, which has errors, and Basis does not have one yet. The "5-year trailing normal" rows use nothing from the future.
- **EIA revisions:** the API gives corrected numbers. We add [EIA's file of original estimates](https://ir.eia.gov/ngs/revisions.html), which starts in June 2015. It shows that 69 of its 565 weeks were later corrected, by up to 14 Bcf. Three gaps remain. Levels before June 2015 are today's version. The file does not date its corrections, so we count each one as public from the next regular report. And it ends on April 10, 2026, because EIA updates it only after a correction, so we assume later weeks have none.
- **LNG exports are not modeled.** They grew a lot over these years, and so did gas production. The models see neither, only their effect on recent storage changes.
- **Reclassified gas counts as a change.** EIA sometimes relabels gas without moving it. In the week ending June 11, 2021, 51 Bcf left the total this way, so storage rose by only 16 Bcf. No forecast could see that coming, and we left the week in.
- **Weather history** is ERA5 as it stands today. The release rule assumes that it was available after 7 days in every year.

## The live forecast

The forecast for the next report uses real weather for the days that are already out, and the 5-year trailing normal for the rest. On December 22, 2026, that was 4 of 7 days, and ridge predicted -63 Bcf for the week ending December 18, against -109 for the 5-year average change. EIA [reported](https://ir.eia.gov/ngs/ngs.html) -101 Bcf on December 23, so ridge missed by 38 and the 5-year average by 8. One week proves little either way, but the baseline won the first one.

The average miss shown next to the forecast comes from the backtest without actual weather.
