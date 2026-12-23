"""Phase 4: forecast next week's change in Lower 48 gas storage, and test it.

Run with: python -m basis.forecast

The test is walk-forward. For every week since November 2015 we go back to the
day after the previous storage report, keep only the numbers that were public
before that day, train, and predict the week. Then we move one week forward.
Weeks that EIA later corrected are seen as first published until the correction
came out.

Leakage is prevented by hiding, not by care: known_before() removes everything
released later, and the training table is built only from what is left. There is
one deliberate exception. The columns ending in "_actual_weather" are given the
real weather of the week being predicted, which nobody has in advance. They
show how good the model would be with a perfect weather forecast. The columns
ending in "_normal_weather" use the 5-year trailing normal instead and have no
exception.
"""

import sys
from datetime import UTC, datetime

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from basis import bronze, config, release_dates, transforms

DAY = pd.Timedelta(days=1)
WEEK = pd.Timedelta(days=7)
LOWER_48_ID = config.STORAGE_SERIES[0].series_id

# The first full week after EIA switched to today's five regions on November
# 16, 2015. Earlier weeks are used only to train.
FIRST_TEST_WEEK = pd.Timestamp("2015-11-20")
HEATING_MONTHS = (11, 12, 1, 2, 3)

FEATURES = ["hdd", "cdd", "level_before_bcf", "last_change_bcf", "season_sin", "season_cos"]

FORECASTS = {
    "five_year_avg_change": "Baseline: 5-year average change",
    "persistence": "Baseline: same as last week",
    "ridge_normal_weather": "Ridge, 5-year trailing normal weather",
    "boosting_normal_weather": "Boosting, 5-year trailing normal weather",
    "ridge_actual_weather": "Ridge, actual weather (not available in advance)",
    "boosting_actual_weather": "Boosting, actual weather (not available in advance)",
}


def make_models():
    """Return new, untrained models. No setting was tuned on the test weeks.

    Ridge is linear regression that keeps its weights small. The scaler puts
    every feature on the same scale first, and learns that scale from the
    training rows only because it is inside the pipeline.
    """
    return {
        "ridge": make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "boosting": GradientBoostingRegressor(random_state=0),
    }


# What was known on a date


def forecast_date(week):
    """Return the day after the previous week's report, usually a Friday."""
    released, _ = release_dates.storage_release((week - WEEK).date(), is_region=False)
    return pd.Timestamp(released) + DAY


def known_before(versions, day, keys):
    """Return each record as it was known before a date.

    versions is oldest first, so the last one left is the newest known.
    """
    return versions[versions["release_date"] < day].drop_duplicates(keys, keep="last")


def add_originals(storage, originals):
    """Put EIA's first published levels before the corrected ones that replaced them.

    EIA's file does not date its corrections. Corrected weeks next to each
    other, or with one unchanged week between them, are treated as a single
    correction. It counts as public from the regular report after its last
    week, which matches the dates in EIA's notes or is a few days later.
    """
    first = originals.set_index(pd.to_datetime(originals["period_end"]))
    today = storage.drop_duplicates("period_end").set_index("period_end")["level_bcf"]
    level = pd.to_numeric(first["value"]).astype("float64").reindex(today.index)
    weeks = today.index[level.notna() & (level != today)].to_series()
    if weeks.empty:
        return storage
    correction = (weeks.diff() > 2 * WEEK).cumsum()
    last_week = weeks.groupby(correction).transform("max")
    public = {
        week: pd.Timestamp(release_dates.storage_release((last + WEEK).date(), False)[0])
        for week, last in last_week.items()
    }
    replaced = storage[storage["period_end"].isin(weeks)].drop_duplicates("period_end")
    before = replaced.assign(level_bcf=replaced["period_end"].map(level))
    after = storage.copy()
    corrected_on = after["period_end"].map(public)
    after["release_date"] = after[["release_date"]].assign(c=corrected_on).max(axis=1)
    return pd.concat([before, after]).sort_values("period_end", kind="stable", ignore_index=True)


def first_published_change(storage, week):
    """Return the net change in the report that first covered this week."""
    released, _ = release_dates.storage_release(week.date(), is_region=False)
    levels = storage_levels(known_before(storage, pd.Timestamp(released) + DAY, ["period_end"]))
    return levels.get(week, np.nan) - levels.get(week - WEEK, np.nan)


def storage_levels(rows):
    """Return the Lower 48 level by Friday. A missing week stays blank."""
    return rows.set_index("period_end")["level_bcf"].sort_index().asfreq("7D")


def daily_degree_days(rows):
    """Return city-weighted degree days by day. A day missing any city stays blank."""
    weighted = pd.DataFrame(
        {
            "period_end": rows["period_end"],
            "hdd": rows["hdd"] * rows["weight"],
            "cdd": rows["cdd"] * rows["weight"],
        }
    )
    days = weighted.groupby("period_end")
    complete = days.size() == len(config.CITIES)
    return days.sum().where(complete).asfreq("D")


# Features


def season(weeks):
    """Turn the date into a point on a circle, so December 31 is next to January 1."""
    angle = 2 * np.pi * weeks.day_of_year / 365.25
    return {"season_sin": np.sin(angle), "season_cos": np.cos(angle)}


def training_table(levels, daily):
    """Return one complete row per past week: the features and the true change."""
    table = pd.DataFrame({"net_change_bcf": levels.diff()})
    table["level_before_bcf"] = levels.shift()
    table["last_change_bcf"] = table["net_change_bcf"].shift()
    table = table.join(daily.rolling(7).sum()).assign(**season(table.index))
    return table.dropna()


def week_weather(daily, week):
    """Return the week's degree days, and how many of its 7 days are real.

    A day that is not known yet gets its 5-year trailing normal: the average of
    the same date in the previous five years.
    """
    days = pd.date_range(week - 6 * DAY, week)
    prior = [
        daily.reindex(days - pd.DateOffset(years=n)).set_axis(days)
        for n in range(1, config.TRAILING_YEARS + 1)
    ]
    real = daily.reindex(days)
    filled = real.fillna(sum(prior) / config.TRAILING_YEARS)
    return filled.sum(skipna=False), int(real["hdd"].notna().sum())


def five_year_average_change(levels, week):
    """Return the average change over the same calendar week in the past five years.

    Levels between two Fridays come from a straight line, as in the gold table.
    """
    by_day = levels.resample("D").interpolate(limit_area="inside")
    ends = [week - pd.DateOffset(years=n) for n in range(1, config.TRAILING_YEARS + 1)]
    changes = [by_day.get(day, np.nan) - by_day.get(day - WEEK, np.nan) for day in ends]
    return float(np.mean(changes))


# Forecasts


def predict_week(week, levels, daily, actual_weather=None):
    """Forecast one week from what was known: two baselines and two models.

    levels and daily must already be cut off by known_before(). actual_weather
    is the exception described at the top of this file.
    """
    table = training_table(levels, daily)
    table = table[table.index < week]
    expected, real_days = week_weather(daily, week)
    weather = {"normal_weather": expected}
    if actual_weather is not None:
        weather["actual_weather"] = actual_weather
    before = week - WEEK
    common = {
        "level_before_bcf": levels[before],
        "last_change_bcf": levels[before] - levels[before - WEEK],
        **season(pd.DatetimeIndex([week])),
    }
    result = {
        "period_end": week,
        "training_weeks": len(table),
        "last_training_week": table.index.max(),
        "real_weather_days": real_days,
        "five_year_avg_change": five_year_average_change(levels, week),
        "persistence": common["last_change_bcf"],
    }
    for name, model in make_models().items():
        model.fit(table[FEATURES], table["net_change_bcf"])
        for kind, degree_days in weather.items():
            row = pd.DataFrame({**common, "hdd": degree_days["hdd"], "cdd": degree_days["cdd"]})
            result[f"{name}_{kind}"] = float(model.predict(row[FEATURES])[0])
    return result


def walk_forward(storage, weather, first_week=FIRST_TEST_WEEK):
    """Predict every week since first_week, each from its own past only.

    A forecast is scored against the change EIA first published, because that is
    the number a trader would have been waiting for.
    """
    latest_weather = daily_degree_days(weather.drop_duplicates(["city", "period_end"], keep="last"))
    actual_weather = latest_weather.rolling(7).sum().dropna()
    weeks = actual_weather.index.intersection(storage["period_end"].unique())
    weeks = weeks[weeks >= first_week]
    results = []
    for week in weeks:
        day = forecast_date(week)
        levels = storage_levels(known_before(storage, day, ["period_end"]))
        daily = daily_degree_days(known_before(weather, day, ["city", "period_end"]))
        results.append(
            {
                "forecast_date": day,
                "net_change_bcf": first_published_change(storage, week),
                **predict_week(week, levels, daily, actual_weather.loc[week]),
            }
        )
    return pd.DataFrame(results)


def next_week(storage, weather, today):
    """Forecast the first week without a report, using everything public today."""
    tomorrow = pd.Timestamp(today) + DAY
    levels = storage_levels(known_before(storage, tomorrow, ["period_end"]))
    daily = daily_degree_days(known_before(weather, tomorrow, ["city", "period_end"]))
    result = predict_week(levels.index.max() + WEEK, levels, daily)
    return pd.DataFrame([{"forecast_date": pd.Timestamp(today), **result}])


# Scores


def is_heating_season(weeks):
    """November to March, when gas mostly leaves storage."""
    return weeks.dt.month.isin(HEATING_MONTHS)


def scorecard(results):
    """Return MAE and RMSE in Bcf for every forecast, overall and by season.

    MAE is the average size of a miss. RMSE punishes big misses more.
    """
    heating = is_heating_season(results["period_end"])
    groups = {
        "All weeks": results,
        "Heating season (Nov-Mar)": results[heating],
        "Injection season (Apr-Oct)": results[~heating],
    }
    rows = []
    for period, weeks in groups.items():
        for column, label in FORECASTS.items():
            miss = weeks[column] - weeks["net_change_bcf"]
            rows.append(
                {
                    "period": period,
                    "forecast": label,
                    "weeks": len(weeks),
                    "mae": miss.abs().mean(),
                    "rmse": np.sqrt((miss**2).mean()),
                }
            )
    return pd.DataFrame(rows)


def typical_miss(results, upcoming, column="ridge_normal_weather"):
    """Return a forecast's MAE in past weeks of the same season as the coming week."""
    same_season = is_heating_season(results["period_end"]) == (
        upcoming["period_end"].month in HEATING_MONTHS
    )
    miss = results[column] - results["net_change_bcf"]
    return miss[same_season].abs().mean()


def mae_by_year(results):
    """Return the MAE of every forecast in each calendar year, so no year is hidden."""
    misses = results[list(FORECASTS)].sub(results["net_change_bcf"], axis=0).abs()
    return misses.groupby(results["period_end"].dt.year.rename("year")).mean()


# Files


def history(raw_storage, raw_originals, raw_weather):
    """Return every version of the Lower 48 levels and of the weather, oldest first.

    The silver tables keep only the newest version of a number. A backtest needs
    the older ones too, so this starts from bronze and adds EIA's originals.
    """
    total = raw_storage[raw_storage["series_id"] == LOWER_48_ID]
    storage = transforms.dated_versions(total, ["series_id", "period_end"], ["value"])
    storage["level_bcf"] = pd.to_numeric(storage["value"]).astype("float64")
    originals = raw_originals.sort_values("ingested_at", kind="stable")
    originals = originals[originals["series_id"] == LOWER_48_ID]
    storage = add_originals(storage, originals.drop_duplicates("period_end", keep="last"))
    weather = transforms.dated_versions(raw_weather, ["city", "period_end"], ["high_f", "low_f"])
    weather["weight"] = weather["city"].map(config.city_weights())
    return storage, weather


def print_scores(results):
    first, last = results["period_end"].min(), results["period_end"].max()
    print(f"\nWalk-forward backtest: {len(results)} weeks, {first:%Y-%m-%d} to {last:%Y-%m-%d}")
    print("Average miss in Bcf. Lower is better.")
    for period, rows in scorecard(results).groupby("period", sort=False):
        print(f"\n{period}, {rows['weeks'].iloc[0]} weeks{'':10}{'MAE':>8}{'RMSE':>8}")
        for row in rows.itertuples():
            print(f"  {row.forecast:50}{row.mae:6.1f}{row.rmse:8.1f}")
    print("\nMAE by calendar year (columns in the order above)")
    for year, row in mae_by_year(results).iterrows():
        print(f"  {year}" + "".join(f"{value:8.1f}" for value in row))


def print_next(row, results):
    print(f"\nNext report: week ending {row['period_end']:%Y-%m-%d}, in Bcf")
    print(f"  Ridge forecast          {row['ridge_normal_weather']:+.0f}")
    print(f"  5-year average change   {row['five_year_avg_change']:+.0f}")
    print(f"  Same as last week       {row['persistence']:+.0f}")
    print(
        f"  Weather: {row['real_weather_days']} of 7 days are real, the rest are the 5-year "
        f"trailing normal.\n  With no real days, ridge missed by {typical_miss(results, row):.0f}"
        " Bcf on average in this season."
    )


def main():
    try:
        raw_storage, _, raw_weather = transforms.read_bronze(config.BRONZE_DIR)
        raw_originals = bronze.read_all(config.BRONZE_DIR / "eia_storage_originals")
        if raw_originals.empty:
            raise RuntimeError(
                "EIA's original figures are missing. Run python -m basis.ingest_originals"
            )
    except RuntimeError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    storage, weather = history(raw_storage, raw_originals, raw_weather)
    print("Testing every week since November 2015. This takes a minute or two.", flush=True)
    results = walk_forward(storage, weather)
    upcoming = next_week(storage, weather, datetime.now(UTC).date())
    print_scores(results)
    print_next(upcoming.iloc[0], results)
    print("\nSaved")
    transforms.save({"forecast_backtest": results, "forecast_next": upcoming}, config.GOLD_DIR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
