"""The Basis dashboard. It only reads files that are already on disk: the gold tables,
the Excel workbook and the assistant's saved answers. It needs no key.

Run with: streamlit run dashboard/app.py
"""

import json
from datetime import UTC, date, datetime

import streamlit as st

from basis import charts, config, forecast, transforms

REGIONS = [series.name for series in config.STORAGE_SERIES]
WORKBOOK = config.PROJECT_ROOT / "models_excel" / "storage_valuation.xlsx"
SAVED_ANSWERS = config.PROJECT_ROOT / "dashboard" / "saved_answers.json"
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


def gold_folder():
    """Your own tables if you built them, or else the ones published with the project."""
    own = config.GOLD_DIR / "storage_weekly.parquet"
    return config.GOLD_DIR if own.is_file() else config.PUBLISHED_GOLD_DIR


def load_forecasts():
    """Return the past forecasts and the next one, or None if they are not built yet."""
    try:
        tables = transforms.load(gold_folder(), ["forecast_backtest", "forecast_next"])
    except RuntimeError:
        return None
    return tables["forecast_backtest"], tables["forecast_next"].iloc[0]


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
        st.warning("A newer storage report is out. These numbers do not include it yet.")

    # The small lines show the past 52 weeks.
    year = charts.region_history(gold["storage_weekly"], charts.LOWER_48, charts.WEEKS_PER_YEAR)
    prices = gold["henry_hub_weekly"].dropna(subset="henry_hub_avg").tail(charts.WEEKS_PER_YEAR)
    level, average, change, cost = st.columns(4)
    level.metric(
        "Gas in storage",
        f"{total['level_bcf']:,.0f} Bcf",
        chart_data=year["level_bcf"].round(),
        chart_type="area",
        border=True,
        height="stretch",
    )
    average.metric(
        "Against the 5-year average",
        f"{total['surplus_pct']:+.1f}%",
        help=f"{total['surplus_bcf']:+,.0f} Bcf. Can differ slightly from EIA's report, because "
        "EIA later revises some old levels.",
        chart_data=year["surplus_pct"].round(1),
        chart_type="area",
        border=True,
        height="stretch",
    )
    change.metric(
        "Net change in the week",
        f"{total['net_change_bcf']:+,.0f} Bcf",
        chart_data=year["net_change_bcf"].round(),
        chart_type="bar",
        border=True,
        height="stretch",
    )
    cost.metric(
        "Henry Hub average price",
        "Not out yet" if price is None else f"${price['henry_hub_avg']:.2f}/MMBtu",
        chart_data=prices["henry_hub_avg"].round(2),
        chart_type="area",
        border=True,
        height="stretch",
    )
    st.caption("The small charts show the past 52 weeks.")

    direction = "went into" if total["net_change_bcf"] >= 0 else "came out of"
    side = "above" if total["surplus_bcf"] >= 0 else "below"
    st.markdown(
        f"In this week, {abs(total['net_change_bcf']):,.0f} Bcf of gas {direction} storage. "
        f"The total is {abs(total['surplus_pct']):.1f}% {side} its average for this date "
        "over the previous five years."
    )
    regions, upcoming = st.columns([3, 2], gap="large")
    with regions:
        st.subheader("Every region against its 5-year average")
        st.altair_chart(charts.region_chart(newest.loc[REGIONS]), width="stretch")
    with upcoming:
        next_report(week)
    with st.expander("What do these words mean?", expanded=True):
        st.markdown(
            "Natural gas is stored underground in the warm months and used in the cold ones, so "
            "the level works like a savings account for winter. **Bcf** is a billion cubic feet "
            "of gas. **Henry Hub** is the pipeline junction in Louisiana whose price is the U.S. "
            "benchmark. **MMBtu** is a million British thermal units, the amount of heat that "
            "gas is priced by."
        )
    st.subheader("The numbers for every region")
    show_table(
        newest.loc[REGIONS].reset_index(),
        [
            "region", "level_bcf", "net_change_bcf", "year_ago_bcf",
            "five_year_avg_bcf", "surplus_bcf", "surplus_pct",
        ],
    )  # fmt: skip


def next_report(newest_week):
    """The forecast for the coming report, always next to the simple average."""
    st.subheader("What the next report may say")
    saved = load_forecasts()
    if saved is None or saved[1]["period_end"] <= newest_week:
        st.markdown("There is no forecast for the next report yet.")
        return
    results, upcoming = saved
    ridge, average = st.columns(2)
    ridge.metric("Model's forecast", f"{upcoming['ridge_normal_weather']:+,.0f} Bcf", border=True)
    average.metric(
        "5-year average", f"{upcoming['five_year_avg_change']:+,.0f} Bcf", border=True
    )
    st.markdown(
        f"Net change in the week ending {long_date(upcoming['period_end'])}. In this season, the "
        f"model has missed by {forecast.typical_miss(results, upcoming):,.0f} Bcf on average, and "
        "the simple 5-year average by "
        f"{forecast.typical_miss(results, upcoming, 'five_year_avg_change'):,.0f}. "
        "The Forecast tab shows every past forecast."
    )


def storage(gold):
    choice, _ = st.columns([1, 2])
    region = choice.selectbox("Region", REGIONS, index=REGIONS.index("South Central"))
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
    saved = load_forecasts()
    if saved is None:
        st.info("There is no forecast yet. Run python -m basis.forecast")
        return
    results, upcoming = saved
    week = upcoming["period_end"]
    st.subheader(f"Lower 48: forecast for the week ending {long_date(week)}")
    if week <= gold["storage_weekly"]["period_end"].max():
        st.warning("This week's report is already out, and the next forecast is not made yet.")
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


def valuation(_gold):
    totals, years, gaps = charts.read_valuation(WORKBOOK)
    made_money = int((years["npv"] > 0).sum())
    st.subheader("What is a year of gas storage worth?")
    st.markdown(
        f"Buy gas in summer, store it, sell it in winter. The Excel model values renting a "
        f"made-up {totals['capacity_bcf']:g} Bcf storage site for one year. At average past "
        "prices it loses money, because summer and winter gas cost almost the same."
    )
    npv, gap, good = st.columns(3)
    npv.metric("Value of one year (NPV)", f"{_dollars(totals['npv'], 1)} million", border=True)
    gap.metric(
        "Winter premium to break even", f"${totals['break_even_gap']:.2f}/MMBtu", border=True
    )
    good.metric("Past years that made money", f"{made_money} of {len(years)}", border=True)
    st.download_button(
        "Download the Excel model",
        WORKBOOK.read_bytes(),
        file_name=WORKBOOK.name,
        type="primary",
        icon=":material/download:",
    )

    st.subheader("The same site in every past year")
    st.altair_chart(charts.valuation_chart(years), width="stretch")
    st.caption(
        "A storage year runs from April to March, and each bar uses its real average prices. Blue years made money and red years lost "
        "it. NPV, net present value, is all the cash of the year valued on its first day. Unit: "
        "millions of dollars."
    )
    st.subheader("If winter gas cost more, and the site were bigger or smaller")
    sizes = [name for name in gaps if name != "gap"]
    table = gaps.set_index("gap")[sizes]
    table.index = [f"${value:.2f}" for value in table.index]
    st.dataframe(
        table.rename_axis("Winter minus summer ($/MMBtu)")
        .style.format(lambda value: _dollars(value, 1))
        .map(lambda value: f"color: {charts.RED}" if value < 0 else ""),
        width="stretch",
    )
    st.caption(
        "NPV in millions of dollars, by price gap and site size. The site, its rent and its "
        "speed limits are assumptions. Prices are past spot prices, not futures that a trader "
        "could have locked in, so this is a teaching model and not a real trade."
    )


def _dollars(value, decimals):
    return f"{'-' if value < 0 else ''}${abs(value):,.{decimals}f}"


def ask_basis(_gold):
    saved = json.loads(SAVED_ANSWERS.read_text("utf-8"))
    answers = saved["answers"]
    right = sum(answer["right"] for answer in answers)
    asked_on = date.fromisoformat(saved["asked_on"])
    newest = date.fromisoformat(saved["newest_week"])
    st.subheader("Ask Basis: answers from the AI assistant")
    st.markdown(
        "The assistant writes its own database query, answers in plain English, and names the "
        "table and week behind each number. Code then checks that the number is really there."
    )
    st.info(
        f"These are saved answers from {long_date(asked_on)}, on data through the week ending "
        f"{long_date(newest)}. The live assistant runs from the project's code, because its free "
        "plan allows only a few questions a day."
    )
    question = st.selectbox(
        "Pick a question",
        answers,
        format_func=lambda answer: f"{answer['group']}: {answer['question']}",
    )
    with st.container(border=True):
        # A dollar sign would start a formula in Markdown.
        st.markdown(question["text"].replace("$", "\\$"))
        verdict = "right" if question["right"] else "wrong"
        answered_by = question["answered_by"].replace(
            ", taking over", " (taking over from the stronger model)"
        )
        st.caption(
            f"Marked {verdict} in the test. Answered by {answered_by} in "
            f"{question['seconds']:.0f} seconds."
        )
    if question["sql"]:
        with st.expander("See the SQL it wrote"):
            for query in question["sql"]:
                st.code(query, language="sql", wrap_lines=True)
    st.caption(
        f"All {len(answers)} test questions are here, and {right} were answered right. The "
        "assistant was improved after a first try on the same questions, so expect less on new "
        "ones. Where an answer says 'normal weather', it means the 5-year trailing normal."
    )


def main():
    st.set_page_config(page_title="Basis: U.S. natural gas", layout="wide")
    # Streamlit leaves a large gap above the title, and has no setting for it.
    st.html("<style>.stMainBlockContainer {padding-top: 3rem; max-width: 80rem;}</style>")
    st.title("Basis")
    st.markdown(
        "How much natural gas the U.S. has in storage, the weather that uses it up, and the price."
    )
    try:
        # Read on every page load, so new data shows up without a restart.
        gold = transforms.load(
            gold_folder(), ["storage_weekly", "henry_hub_weekly", "market_weekly"]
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
        "Valuation": valuation,
        "Ask Basis": ask_basis,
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
