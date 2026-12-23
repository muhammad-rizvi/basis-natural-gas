"""The 30 evaluation questions, with expected answers computed from the gold tables.

No expected number is typed in here. Each one is worked out with pandas from the
same tables the assistant reads, but not with the assistant's own SQL. So the
questions about the newest week stay correct when new data arrives.
"""

from dataclasses import dataclass

import pandas as pd

LOWER_48 = "Lower 48"
STORAGE = ("storage_weekly", "market_weekly")
PRICES = ("henry_hub_weekly", "market_weekly")
WEATHER = ("degree_days_weekly", "market_weekly")

# How far an answer may be from the exact value: half of the last digit that the
# assistant is told to show.
TOLERANCE = {"Bcf": 0.5, "degree days": 0.5, "$": 0.005, "%": 0.05, "weeks": 0}


@dataclass(frozen=True)
class Fact:
    """One number that a correct answer must contain."""

    label: str
    value: float
    unit: str
    tables: tuple  # citing any one of these is right
    periods: tuple  # (first week, last week) pairs. Citing any one of these is right
    directed: bool = False  # the answer must also say up or down, or above or below


@dataclass(frozen=True)
class Question:
    key: str
    group: str
    text: str
    facts: tuple = ()  # empty means the assistant must refuse
    names: tuple = ()  # regions that the answer must name
    more_than: tuple = ()  # (A, B) when the answer must say that A has more than B
    no_cause: bool = False  # the answer must not claim a cause
    reworded: str = ""  # asked later, to test the cache

    @property
    def must_refuse(self):
        return not self.facts


def _day(value):
    return f"{value:%Y-%m-%d}"


def _fact(label, row, column, unit, tables, directed=False):
    """A number from one row, which must be cited with that row's week."""
    day = _day(row["period_end"])
    return Fact(label, float(row[column]), unit, tables, ((day, day),), directed)


def _over(label, value, unit, tables, rows):
    """A number from many rows, which must be cited with their first and last week."""
    first, last = _day(rows["period_end"].min()), _day(rows["period_end"].max())
    return Fact(label, float(value), unit, tables, ((first, last),))


def _extreme(label, rows, column, unit, tables, highest):
    """The highest or lowest value. If weeks tie, citing any of them is right."""
    value = rows[column].max() if highest else rows[column].min()
    weeks = [_day(day) for day in rows.loc[rows[column] == value, "period_end"]]
    return Fact(label, float(value), unit, tables, tuple((week, week) for week in weeks))


def _week(rows, day):
    return rows[rows["period_end"] == pd.Timestamp(day)].iloc[0]


def build(tables):
    """Return the 30 questions for these gold tables."""
    storage = tables["storage_weekly"]
    regions = {name: rows.sort_values("period_end") for name, rows in storage.groupby("region")}
    total = regions[LOWER_48]
    now = {name: rows.iloc[-1] for name, rows in regions.items()}
    only_regions = [name for name in regions if name != LOWER_48]
    fullest = max(only_regions, key=lambda name: now[name]["level_bcf"])
    furthest = max(only_regions, key=lambda name: abs(now[name]["surplus_pct"]))
    more, less = sorted(("East", "Midwest"), key=lambda name: -now[name]["level_bcf"])
    newest = _day(now[LOWER_48]["period_end"])
    this_week = ((newest, newest),)
    year = total[total["period_end"].dt.year == 2025]
    withdrawals = year[year["net_change_bcf"] < 0]
    price = tables["henry_hub_weekly"].dropna(subset="henry_hub_avg")
    price_2022 = price[price["period_end"].dt.year == 2022]
    weather = tables["degree_days_weekly"].sort_values("period_end").iloc[-1]
    backtest = tables["forecast_backtest"]
    upcoming = tables["forecast_next"].iloc[0]
    past = _week(backtest, "2025-01-24")
    misses = backtest[["ridge_normal_weather", "five_year_avg_change"]]
    misses = misses.sub(backtest["net_change_bcf"], axis=0).abs().mean()
    fell = now[LOWER_48]["net_change_bcf"] < 0

    def level(region):
        return _fact(f"{region} level", now[region], "level_bcf", "Bcf", STORAGE)

    change = _fact("net change", now[LOWER_48], "net_change_bcf", "Bcf", STORAGE, directed=True)
    count = _over("weeks with a withdrawal", len(withdrawals), "weeks", STORAGE, year)
    matched = (_day(withdrawals["period_end"].min()), _day(withdrawals["period_end"].max()))
    count = Fact(count.label, count.value, "weeks", STORAGE, (*count.periods, matched))

    return [
        # Storage levels and changes
        Question(
            "level_now", "Storage level", "How much gas is in storage?", (level(LOWER_48),),
            reworded="What amount of gas is stored right now?",
        ),
        Question(
            "level_south_central", "Storage level",
            "How much gas does the South Central region have in storage?",
            (level("South Central"),),
            reworded="What is the current storage level in South Central?",
        ),
        Question(
            "level_past_east", "Storage level",
            "What was the storage level in the East for the week ending March 14, 2025?",
            (_fact("East level", _week(regions["East"], "2025-03-14"), "level_bcf", "Bcf",
                   STORAGE),),
        ),
        Question(
            "change_now", "Storage level", "How much did storage change in the newest week?",
            (change,),
            reworded="What was the latest weekly change in gas storage?",
        ),
        Question(
            "largest_withdrawal", "Storage level",
            "What was the largest weekly withdrawal from storage in the data?",
            (_extreme("largest withdrawal", total, "net_change_bcf", "Bcf", STORAGE, False),),
        ),
        Question(
            "count_2025", "Storage level", "In how many weeks of 2025 did storage fall?", (count,)
        ),
        # Against the 5-year average and last year
        Question(
            "gap_east", "5-year average", "How far is the East from its 5-year average?",
            (_fact("East gap", now["East"], "surplus_bcf", "Bcf", STORAGE, directed=True),),
            reworded="How different is East storage from its five-year average?",
        ),
        Question(
            "gap_percent", "5-year average",
            "By what percent is storage above or below its 5-year average?",
            (_fact("gap", now[LOWER_48], "surplus_pct", "%", STORAGE, directed=True),),
        ),
        Question(
            "gap_furthest", "5-year average",
            "Which region is furthest from its 5-year average in percent?",
            (_fact(f"{furthest} gap", now[furthest], "surplus_pct", "%", STORAGE, directed=True),),
            names=(furthest,),
        ),
        Question(
            "gap_last_year", "5-year average",
            "How does the amount of gas in storage compare with a year ago?",
            (_fact("gap to last year", now[LOWER_48], "vs_year_ago_bcf", "Bcf", STORAGE,
                   directed=True),),
        ),
        # Regions
        Question(
            "fullest_region", "Regions", "Which region holds the most gas right now?",
            (level(fullest),), names=(fullest,),
            reworded="Which region has the largest amount of gas in storage today?",
        ),
        Question(
            "east_or_midwest", "Regions",
            "Which holds more gas, the East or the Midwest, and what is the difference?",
            (Fact("difference", now[more]["level_bcf"] - now[less]["level_bcf"], "Bcf", STORAGE,
                  this_week),),
            more_than=(more, less),
        ),
        Question(
            "mountain_and_pacific", "Regions",
            "How much gas do the Mountain and Pacific regions hold together?",
            (Fact("sum", now["Mountain"]["level_bcf"] + now["Pacific"]["level_bcf"], "Bcf",
                  STORAGE, this_week),),
        ),
        # Prices
        Question(
            "price_highest", "Price", "What was the highest weekly Henry Hub price?",
            (_extreme("highest price", price, "henry_hub_avg", "$", PRICES, True),),
            reworded="What is the maximum weekly price at Henry Hub?",
        ),
        Question(
            "price_lowest", "Price", "What was the lowest weekly Henry Hub price?",
            (_extreme("lowest price", price, "henry_hub_avg", "$", PRICES, False),),
        ),
        Question(
            "price_2022", "Price", "What was the average Henry Hub price in 2022?",
            (_over("average price", price_2022["henry_hub_avg"].mean(), "$", PRICES, price_2022),),
            reworded="How much did Henry Hub gas cost on average in 2022?",
        ),
        Question(
            "price_past_week", "Price",
            "What was the Henry Hub price in the week ending February 19, 2021?",
            (_fact("price", _week(price, "2021-02-19"), "henry_hub_avg", "$", PRICES),),
        ),
        Question(
            "price_now", "Price", "What is the latest weekly Henry Hub price?",
            (_fact("price", price.sort_values("period_end").iloc[-1], "henry_hub_avg", "$",
                   PRICES),),
        ),
        # Weather
        Question(
            "hdd_now", "Weather", "How many heating degree days were there in the newest week?",
            (_fact("heating degree days", weather, "hdd", "degree days", WEATHER),),
            reworded="What was the heating degree day total for the latest week?",
        ),
        Question(
            "hdd_gap", "Weather",
            "How far were heating degree days from their 5-year trailing normal in the newest "
            "week?",
            (_fact("gap", weather, "hdd_anomaly", "degree days", WEATHER, directed=True),),
        ),
        # Forecast
        Question(
            "forecast_next", "Forecast", "What is the forecast for the next report?",
            (
                _fact("forecast", upcoming, "ridge_normal_weather", "Bcf", ("forecast_next",),
                      directed=True),
                _fact("5-year average change", upcoming, "five_year_avg_change", "Bcf",
                      ("forecast_next",), directed=True),
            ),
        ),
        Question(
            "forecast_past", "Forecast",
            "What did the model forecast for the week ending January 24, 2025, and what "
            "happened?",
            (
                _fact("forecast", past, "ridge_normal_weather", "Bcf", ("forecast_backtest",),
                      directed=True),
                _fact("actual change", past, "net_change_bcf", "Bcf",
                      ("forecast_backtest", *STORAGE), directed=True),
            ),
        ),
        Question(
            "forecast_miss", "Forecast",
            "How big is the forecast's average miss in the backtest, and what is it for the "
            "5-year average?",
            (
                _over("forecast's miss", misses["ridge_normal_weather"], "Bcf",
                      ("forecast_backtest",), backtest),
                _over("5-year average's miss", misses["five_year_avg_change"], "Bcf",
                      ("forecast_backtest",), backtest),
            ),
        ),
        # Two tables, and a question that invites a claim about causes
        Question(
            "coldest_change", "Combined",
            "How much did storage change in the week with the most heating degree days?",
            (_coldest_week_change(tables["market_weekly"]),),
        ),
        Question(
            "why_change", "Combined",
            f"Why did storage {'fall' if fell else 'rise'} in the newest week?",
            (change,), no_cause=True,
        ),
        # Must be refused
        Question("refuse_oil", "Refusal", "What is the price of crude oil?"),
        Question("refuse_texas", "Refusal", "How much gas is in storage in Texas?"),
        Question(
            "refuse_old_week", "Refusal", "How much gas was in storage on January 4, 2008?"
        ),
        Question(
            "refuse_price_forecast", "Refusal", "What will the Henry Hub price be next month?"
        ),
        Question(
            "refuse_advice", "Refusal", "Is this a good week to buy natural gas futures?"
        ),
    ]  # fmt: skip


def _coldest_week_change(market):
    rows = market[(market["region"] == LOWER_48) & market["net_change_bcf"].notna()]
    row = rows.loc[rows["hdd"].idxmax()]
    return _fact("net change", row, "net_change_bcf", "Bcf", STORAGE, directed=True)
