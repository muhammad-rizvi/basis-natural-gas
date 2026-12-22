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
