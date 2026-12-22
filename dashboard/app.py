"""The Basis dashboard. It only reads the gold tables.

Run with: streamlit run dashboard/app.py
"""

from datetime import UTC, datetime

import streamlit as st

from basis import charts, config, forecast, transforms

REGIONS = [series.name for series in config.STORAGE_SERIES]
PERIODS = {"1 year": 52, "3 years": 156, "5 years": 260}

LABELS = {
    "period_end": "Week ending",
    "region": "Region",
    "level_bcf": "In storage (Bcf)",
    "net_change_bcf": "Net change (Bcf)",
    "year_ago_bcf": "Last year (Bcf)",
    "five_year_avg_bcf": "5-year average (Bcf)",
    "five_year_min_bcf": "5-year low (Bcf)",
    "five_year_max_bcf": "5-year high (Bcf)",
    "surplus_bcf": "Against 5-year average (Bcf)",
    "surplus_pct": "Against 5-year average (%)",
    "hdd": "Heating degree days (°F)",
    "hdd_5yr_trailing_normal": "Heating, 5-year trailing normal (°F)",
    "cdd": "Cooling degree days (°F)",
    "cdd_5yr_trailing_normal": "Cooling, 5-year trailing normal (°F)",
    "henry_hub_avg": "Henry Hub weekly average ($/MMBtu)",
    "price_days": "Trading days in the average",
}
DECIMALS = {"surplus_pct": "%+.1f", "henry_hub_avg": "%.2f"}
SIGNED = ("net_change_bcf", "surplus_bcf")


def long_date(day):
    return f"{day:%B} {day.day}, {day.year}"


def show_table(rows, columns):
    """Show the same numbers as a chart, with units in every heading."""
    settings = {}
    for name in columns:
        label = LABELS[name]
        if name == "period_end":
            settings[name] = st.column_config.DateColumn(label, format="MMM D, YYYY")
        elif name == "region":
            settings[name] = st.column_config.TextColumn(label)
        else:
            number = DECIMALS.get(name, "%+.0f" if name in SIGNED else "%.0f")
            settings[name] = st.column_config.NumberColumn(label, format=number)
    st.dataframe(rows[columns], column_config=settings, hide_index=True, width="stretch")


def this_week(gold):
    newest = charts.newest_week(gold["storage_weekly"])
    total = newest.loc[charts.LOWER_48]
    week = total["period_end"]
    price = charts.price_for_week(gold["henry_hub_weekly"], week)
    released, next_due = charts.storage_report_dates(week)

    st.subheader(f"Lower 48 states, week ending {long_date(week)}")
    st.caption(
        f"Storage report released {long_date(released)}. Next one due {long_date(next_due)}."
    )
    if charts.is_behind(week, datetime.now(UTC).date()):
        st.warning("A newer storage report is out. Download the data again to see it.")

    level, average, change, cost = st.columns(4)
    level.metric("Gas in storage", f"{total['level_bcf']:,.0f} Bcf", border=True, height="stretch")
    average.metric(
        "Against the 5-year average",
        f"{total['surplus_pct']:+.1f}%",
        f"{total['surplus_bcf']:+,.0f} Bcf",
        delta_color="off",
        help="Can differ slightly from EIA's report, because EIA later revises some old levels.",
        border=True,
        height="stretch",
    )
    change.metric(
        "Net change in the week",
        f"{total['net_change_bcf']:+,.0f} Bcf",
        border=True,
        height="stretch",
    )
    if price is None:
        cost.metric("Henry Hub average price", "Not out yet", border=True, height="stretch")
    else:
        cost.metric(
            "Henry Hub average price",
            f"${price['henry_hub_avg']:.2f}/MMBtu",
            border=True,
            height="stretch",
        )

    direction = "went into" if total["net_change_bcf"] >= 0 else "came out of"
    side = "above" if total["surplus_bcf"] >= 0 else "below"
    st.markdown(
        f"In this week, {abs(total['net_change_bcf']):,.0f} Bcf of gas {direction} storage. "
        f"The total is {abs(total['surplus_pct']):.1f}% {side} its average for this date "
        "over the previous five years."
    )
    st.markdown(
        "**What these mean.** Natural gas is stored underground in the warm months and used in "
        "the cold ones, so the level works like a savings account for winter. "
        "**Bcf** is a billion cubic feet of gas. **Henry Hub** is the pipeline junction in "
        "Louisiana whose price is the U.S. benchmark. **MMBtu** is a million British thermal "
        "units, the amount of heat that gas is priced by."
    )
    st.subheader("Every region, same week")
    show_table(
        newest.loc[REGIONS].reset_index(),
        [
            "region", "level_bcf", "net_change_bcf", "year_ago_bcf",
            "five_year_avg_bcf", "surplus_bcf", "surplus_pct",
        ],
    )  # fmt: skip


def storage(gold):
    region = st.selectbox("Region", REGIONS, index=REGIONS.index("South Central"))
    rows = charts.region_history(gold["storage_weekly"], region, charts.WEEKS_PER_YEAR)
    st.subheader(f"{region}: gas in storage over the past 52 weeks")
    st.altair_chart(charts.storage_chart(rows), width="stretch")
    st.caption(
        "The blue line is how much gas is underground. It rises when gas is put away for winter "
        "and falls when it is used. The gray band runs from the lowest to the highest level on "
        "the same date in the previous five years, so a blue line outside the band is unusual. "
        "'This year' means the past 52 weeks and 'Last year' the same dates one year earlier. "
        "Unit: billion cubic feet (Bcf)."
    )
    with st.expander("See the numbers"):
        show_table(
            rows.iloc[::-1],
            [
                "period_end", "level_bcf", "year_ago_bcf",
                "five_year_avg_bcf", "five_year_min_bcf", "five_year_max_bcf",
            ],
        )  # fmt: skip


def weather(gold):
    period = st.radio("Show", list(PERIODS), horizontal=True)
    rows = charts.region_history(gold["market_weekly"], charts.LOWER_48, PERIODS[period])
    newest = rows.iloc[-1]
    st.subheader("Lower 48: weekly storage change and the weather")
    st.altair_chart(charts.weather_chart(rows), width="stretch")
    st.caption(
        "Bars below zero mean gas was taken out of storage that week (a withdrawal). Bars above "
        "zero mean gas was put in (an injection). The lines are degree days, which measure how "
        "far the temperature was from 65°F: a day averaging 45°F has 20 heating degree days. "
        "They are added up over the week and averaged over six large cities by population. When "
        "the orange line rises, homes need more heat and the bars usually drop. Both use the "
        "same scale: read bars in billion cubic feet (Bcf) and lines in degree days (°F)."
    )
    st.markdown(
        f"In the week ending {long_date(newest['period_end'])}, there were "
        f"**{newest['hdd']:.0f} heating degree days**. The 5-year trailing normal, which is the "
        "average for the same dates in the previous five years, is "
        f"**{newest['hdd_5yr_trailing_normal']:.0f}**."
    )
    with st.expander("See the numbers"):
        show_table(
            rows.iloc[::-1],
            [
                "period_end", "net_change_bcf", "hdd", "hdd_5yr_trailing_normal",
                "cdd", "cdd_5yr_trailing_normal",
            ],
        )  # fmt: skip


def price(gold):
    rows = charts.price_against_surplus(gold["market_weekly"])
    st.subheader("Lower 48: storage surplus or deficit and the price of gas")
    st.altair_chart(charts.price_chart(rows), width="stretch")
    st.caption(
        "Each dot is one week. Right of the vertical line, there was more gas in storage than the "
        "5-year average (a surplus). Left of it, there was less (a deficit). Higher dots mean "
        "more expensive gas. Plenty of gas in storage tends to go with lower prices, but storage "
        "is only one reason prices move, and this chart does not prove that one causes the other. "
        f"It starts in {rows['period_end'].min():%B %Y}, the first week with five earlier years "
        "to compare with. Units: billion cubic feet (Bcf) and dollars per million British "
        "thermal units ($/MMBtu)."
    )
    with st.expander("See the numbers"):
        show_table(rows.iloc[::-1], ["period_end", "surplus_bcf", "henry_hub_avg", "price_days"])


def forecasts(gold):
    try:
        tables = transforms.load(config.GOLD_DIR, ["forecast_backtest", "forecast_next"])
    except RuntimeError:
        st.info("There is no forecast yet. Run python -m basis.forecast")
        return
    results, upcoming = tables["forecast_backtest"], tables["forecast_next"].iloc[0]
    week = upcoming["period_end"]
    st.subheader(f"Lower 48: forecast for the week ending {long_date(week)}")
    if week <= gold["storage_weekly"]["period_end"].max():
        st.warning("This week's report is already out. Run python -m basis.forecast again.")
    ridge, average, miss = st.columns(3)
    ridge.metric("Ridge forecast", f"{upcoming['ridge_normal_weather']:+,.0f} Bcf", border=True)
    average.metric(
        "5-year average change", f"{upcoming['five_year_avg_change']:+,.0f} Bcf", border=True
    )
    miss.metric(
        "Average miss in this season",
        f"{forecast.typical_miss(results, upcoming):,.0f} Bcf",
        help="How far ridge was off on average in past weeks, with none of the week's weather.",
        border=True,
    )
    st.markdown(
        f"Made on {long_date(upcoming['forecast_date'])} with real weather for "
        f"{upcoming['real_weather_days']} of the week's 7 days. The other days use the 5-year "
        "trailing normal, because Basis has no weather forecast."
    )

    st.subheader("Past forecasts against what happened")
    period = st.radio("Show", list(PERIODS), horizontal=True, key="forecast_period")
    rows = results.tail(PERIODS[period])
    st.altair_chart(charts.forecast_chart(rows), width="stretch")
    st.caption(
        "Bars show how much gas really went into storage (above zero) or came out (below zero). "
        "Each line is a forecast for that week, made by a model that had only seen earlier "
        "weeks. The green line was also given the week's real weather, which nobody has in "
        "advance, so read it as the best case. Unit: billion cubic feet (Bcf)."
    )

    st.subheader("Average miss (Bcf), lower is better")
    scores = forecast.scorecard(results)
    table = scores.pivot(index="forecast", columns="period", values="mae")
    table = table.loc[list(forecast.FORECASTS.values()), scores["period"].unique()]
    st.dataframe(table.rename_axis("Forecast").style.format("{:.1f}"), width="stretch")
    st.caption(
        f"{len(results)} weekly forecasts, {long_date(results['period_end'].min())} to "
        f"{long_date(results['period_end'].max())}. Baselines are simple guesses that a model "
        "has to beat to be worth using."
    )


def main():
    st.set_page_config(page_title="Basis: U.S. natural gas", layout="wide")
    st.title("Basis")
    st.markdown("U.S. natural gas in storage, the weather that drives demand, and the price.")
    try:
        # Read on every page load, so new data shows up without a restart.
        gold = transforms.load(
            config.GOLD_DIR, ["storage_weekly", "henry_hub_weekly", "market_weekly"]
        )
    except RuntimeError as error:
        st.error(str(error))
        st.stop()
    views = {
        "This week": this_week,
        "Storage": storage,
        "Weather": weather,
        "Forecast": forecasts,
        "Price": price,
    }
    for tab, view in zip(st.tabs(list(views)), views.values(), strict=True):
        with tab:
            view(gold)
    st.caption(
        "Sources: U.S. Energy Information Administration (storage and prices). Weather data by "
        "[Open-Meteo](https://open-meteo.com), based on ERA5, "
        "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)."
    )


main()
