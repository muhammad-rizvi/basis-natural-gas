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
