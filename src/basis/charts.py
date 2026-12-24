"""Phase 3: the numbers and charts behind the dashboard.

Every function takes gold tables and returns a table or a chart, so it can be
tested without opening the app. dashboard/app.py only arranges them on a page.
"""

from datetime import date, timedelta

import altair as alt
import pandas as pd
from openpyxl import load_workbook

from basis import release_dates

LOWER_48 = "Lower 48"
WEEKS_PER_YEAR = 52

# Chosen for a dark background. The three series colors stay apart for color-blind readers.
BLUE = "#338ced"
ORANGE = "#e76624"
GREEN = "#00a888"
GRAY = "#94a3b5"
FAINT = "#586880"  # for what sits behind the lines: ranges and past bars
RED = "#eb6263"
INK = "#e6ebf1"  # chart labels, same as textColor in .streamlit/config.toml
BACKGROUND = "#0f151d"  # same as backgroundColor there

DATE_AXIS = alt.Axis(
    title="Week ending", format="%b %Y", grid=False, tickCount="month", labelOverlap=True
)
DATE_TOOLTIP = alt.Tooltip("period_end:T", title="Week ending", format="%b %-d, %Y")


# Numbers


def newest_week(storage):
    """Return the newest storage week, one row per region."""
    return storage[storage["period_end"] == storage["period_end"].max()].set_index("region")


def price_for_week(henry_hub, period_end):
    """Return that week's price row, or None if it is not out yet.

    We never show another week's price in its place.
    """
    rows = henry_hub[henry_hub["period_end"] == period_end].dropna(subset="henry_hub_avg")
    return None if rows.empty else rows.iloc[0]


def storage_report_dates(period_end):
    """Return when this storage week came out, and when the next one is due."""
    friday = period_end.date()
    released, _ = release_dates.storage_release(friday, is_region=False)
    next_due, _ = release_dates.storage_release(friday + timedelta(days=7), is_region=False)
    return released, next_due


def is_behind(period_end, today: date):
    """True when a newer storage report came out before today."""
    return storage_report_dates(period_end)[1] < today


def region_history(table, region, weeks):
    """Return one region's newest weeks, oldest first."""
    return table[table["region"] == region].sort_values("period_end").tail(weeks)


def price_against_surplus(market):
    """Return Lower 48 weeks that have a 5-year average, marked by how recent they are."""
    rows = market[market["region"] == LOWER_48].dropna(subset=["surplus_bcf", "henry_hub_avg"])
    rows = rows.sort_values("period_end").reset_index(drop=True)
    from_newest = len(rows) - 1 - rows.index
    rows["when"] = "Earlier weeks"
    rows.loc[from_newest < WEEKS_PER_YEAR, "when"] = "Past 52 weeks"
    rows.loc[from_newest == 0, "when"] = "Newest week"
    return rows


def read_valuation(path):
    """Return what Excel saved in the workbook: the totals, past years, and price gap table.

    Nothing is calculated here, so the page cannot disagree with the workbook.
    """
    book = load_workbook(path, data_only=True)
    inputs, results = book["Inputs"], book["Results"]
    totals = {
        "summer_price": inputs["C12"].value,
        "winter_price": inputs["C13"].value,
        "capacity_bcf": inputs["C15"].value,
        "npv": results["C5"].value,
        "break_even_gap": results["C15"].value,
    }
    years = []
    for row in book["History"].iter_rows(min_row=6, min_col=2, max_col=18, values_only=True):
        if row[0] == "Average":
            break
        years.append({"storage_year": row[0], "gap": row[15], "npv": row[16]})
    sizes = [f"{cell.value:g} Bcf" for cell in results["D24:H24"][0]]
    gaps = [
        {"gap": row[0], **dict(zip(sizes, row[1:], strict=True))}
        for row in results.iter_rows(
            min_row=25, max_row=31, min_col=3, max_col=8, values_only=True
        )
    ]
    return totals, pd.DataFrame(years), pd.DataFrame(gaps)


# Charts


def _bcf(field, title, signed=False):
    return alt.Tooltip(f"{field}:Q", title=title, format="+,.0f" if signed else ",.0f")


def _colors(names_and_colors):
    names, colors = zip(*names_and_colors, strict=True)
    return alt.Color(
        "series:N",
        scale=alt.Scale(domain=list(names), range=list(colors)),
        legend=alt.Legend(title=None, orient="top", symbolOpacity=1, labelLimit=300),
    )


def _hover_line(rows, tooltip):
    """A vertical line that follows the mouse and shows every number for that week."""
    hover = alt.selection_point(
        fields=["period_end"], nearest=True, on="pointerover", clear="pointerout", empty=False
    )
    return (
        alt.Chart(rows)
        .mark_rule(color=GRAY)
        .encode(
            x="period_end:T",
            opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=tooltip,
        )
        .add_params(hover)
    )


def storage_chart(rows):
    """Storage level against last year and the range of the previous five years."""
    colors = _colors(
        [
            ("This year", BLUE),
            ("Last year", ORANGE),
            ("5-year average", GRAY),
            ("5-year range", FAINT),
        ]
    )
    base = alt.Chart(rows).encode(x=alt.X("period_end:T", axis=DATE_AXIS))

    def line(column, name, **style):
        return (
            base.transform_calculate(series=f"'{name}'")
            .mark_line(strokeWidth=2, **style)
            .encode(y=f"{column}:Q", color=colors)
        )

    band = (
        base.transform_calculate(series="'5-year range'")
        .mark_area(opacity=0.6)
        .encode(
            y=alt.Y("five_year_min_bcf:Q", title="Gas in storage (Bcf)"),
            y2="five_year_max_bcf:Q",
            color=colors,
        )
    )
    tooltip = [
        DATE_TOOLTIP,
        _bcf("level_bcf", "This year (Bcf)"),
        _bcf("year_ago_bcf", "Last year (Bcf)"),
        _bcf("five_year_avg_bcf", "5-year average (Bcf)"),
        _bcf("five_year_min_bcf", "5-year low (Bcf)"),
        _bcf("five_year_max_bcf", "5-year high (Bcf)"),
    ]
    return alt.layer(
        band,
        line("five_year_avg_bcf", "5-year average", strokeDash=[6, 4]),
        line("year_ago_bcf", "Last year"),
        line("level_bcf", "This year"),
        _hover_line(rows, tooltip),
    ).properties(height=420)


def weather_chart(rows):
    """Weekly storage change as bars, with degree days drawn over them.

    Both share one axis, so one step up is 1 Bcf for a bar and 1 degree day for
    a line. Two separate axes could be stretched to make any two series match.
    """
    colors = _colors(
        [
            ("Net change in storage (Bcf)", FAINT),
            ("Heating degree days", ORANGE),
            ("Cooling degree days", BLUE),
        ]
    )
    base = alt.Chart(rows).encode(x=alt.X("period_end:T", axis=DATE_AXIS))
    bars = (
        base.transform_calculate(
            series="'Net change in storage (Bcf)'",
            zero="0",
            start="timeOffset('day', datum.period_end, -3)",
            end="timeOffset('day', datum.period_end, 3)",
        )
        .mark_bar()
        .encode(
            x=alt.X("start:T", axis=DATE_AXIS),
            x2="end:T",
            y=alt.Y("net_change_bcf:Q", title="Bcf (bars)  |  degree days, °F (lines)"),
            y2="zero:Q",
            color=colors,
        )
    )

    def line(column, name):
        return (
            base.transform_calculate(series=f"'{name}'")
            .mark_line(strokeWidth=2)
            .encode(y=f"{column}:Q", color=colors)
        )

    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GRAY).encode(y="y:Q")
    tooltip = [
        DATE_TOOLTIP,
        _bcf("net_change_bcf", "Net change (Bcf)", signed=True),
        _bcf("hdd", "Heating degree days (°F)"),
        _bcf("hdd_5yr_trailing_normal", "Heating, 5-year trailing normal (°F)"),
        _bcf("cdd", "Cooling degree days (°F)"),
        _bcf("cdd_5yr_trailing_normal", "Cooling, 5-year trailing normal (°F)"),
    ]
    return alt.layer(
        bars,
        zero,
        line("cdd", "Cooling degree days"),
        line("hdd", "Heating degree days"),
        _hover_line(rows, tooltip),
    ).properties(height=420)


def forecast_chart(rows):
    """What really happened as bars, with three forecasts of it as lines."""
    lines = {
        "five_year_avg_change": ("5-year average change", ORANGE),
        "ridge_normal_weather": ("Ridge, 5-year trailing normal weather", BLUE),
        "ridge_actual_weather": ("Ridge, actual weather (not available in advance)", GREEN),
    }
    colors = _colors([("What happened", FAINT), *lines.values()])
    title = "Net change in storage (Bcf)"
    base = alt.Chart(rows).encode(x=alt.X("period_end:T", axis=DATE_AXIS))
    bars = (
        base.transform_calculate(
            series="'What happened'",
            zero="0",
            start="timeOffset('day', datum.period_end, -3)",
            end="timeOffset('day', datum.period_end, 3)",
        )
        .mark_bar()
        .encode(
            x=alt.X("start:T", axis=DATE_AXIS),
            x2="end:T",
            y=alt.Y("net_change_bcf:Q", title=title),
            y2="zero:Q",
            color=colors,
        )
    )
    drawn = [
        base.transform_calculate(series=f"'{name}'")
        .mark_line(strokeWidth=2)
        .encode(y=f"{column}:Q", color=colors)
        for column, (name, _) in lines.items()
    ]
    tooltip = [DATE_TOOLTIP, _bcf("net_change_bcf", "What happened (Bcf)", signed=True)]
    tooltip += [_bcf(column, f"{name} (Bcf)", signed=True) for column, (name, _) in lines.items()]
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GRAY).encode(y="y:Q")
    return alt.layer(bars, zero, *drawn, _hover_line(rows, tooltip)).properties(height=420)


def price_chart(rows):
    """One dot per week: storage surplus or deficit against the Henry Hub price."""
    kinds = {"Earlier weeks": FAINT, "Past 52 weeks": BLUE, "Newest week": ORANGE}
    base = alt.Chart(rows).encode(
        x=alt.X(
            "surplus_bcf:Q",
            title="Storage above or below its 5-year average (Bcf)",
            axis=alt.Axis(tickCount=10),
        ),
        y=alt.Y("henry_hub_avg:Q", title="Henry Hub weekly average price ($/MMBtu)"),
        tooltip=[
            DATE_TOOLTIP,
            _bcf("surplus_bcf", "Against 5-year average (Bcf)", signed=True),
            alt.Tooltip("henry_hub_avg:Q", title="Price ($/MMBtu)", format="$.2f"),
        ],
    )
    # One layer per group, so recent weeks are drawn on top of older ones.
    dots = [
        base.transform_filter(alt.datum.when == kind)
        .mark_circle(size=220 if kind == "Newest week" else 70, opacity=1, stroke=BACKGROUND)
        .encode(
            color=alt.Color(
                "when:N",
                scale=alt.Scale(domain=list(kinds), range=list(kinds.values())),
                legend=alt.Legend(title=None, orient="top", symbolOpacity=1),
            )
        )
        for kind in kinds
    ]
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=GRAY).encode(x="x:Q")
    return alt.layer(zero, *dots).properties(height=460)


def region_chart(newest):
    """Each region's gap to its 5-year average, as bars from zero."""
    rows = newest.reset_index()
    rows["label"] = rows["surplus_pct"].map("{:+.1f}%".format)
    base = alt.Chart(rows).encode(
        y=alt.Y("region:N", sort=list(rows["region"]), title=None),
        x=alt.X(
            "surplus_pct:Q",
            title="Storage above or below its 5-year average (%)",
            scale=alt.Scale(padding=36),
        ),
        tooltip=[
            alt.Tooltip("region:N", title="Region"),
            _bcf("level_bcf", "In storage (Bcf)"),
            _bcf("surplus_bcf", "Against 5-year average (Bcf)", signed=True),
            alt.Tooltip("surplus_pct:Q", title="Against 5-year average (%)", format="+.1f"),
        ],
    )
    bars = base.mark_bar(size=20, cornerRadiusEnd=4).encode(
        color=alt.condition("datum.surplus_pct < 0", alt.value(ORANGE), alt.value(BLUE))
    )
    # The label sits past the end of its bar, on whichever side of zero that is.
    above = base.transform_filter("datum.surplus_pct >= 0").mark_text(align="left", dx=6)
    below = base.transform_filter("datum.surplus_pct < 0").mark_text(align="right", dx=-6)
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=GRAY).encode(x="x:Q")
    labels = [
        layer.encode(text="label:N", color=alt.value(INK)) for layer in (above, below)
    ]
    return alt.layer(bars, zero, *labels).properties(height=300)


def valuation_chart(years):
    """What the made-up storage site would have earned in each past year."""
    base = alt.Chart(years).encode(
        y=alt.Y("storage_year:N", sort=None, title=None),
        x=alt.X(
            "npv:Q",
            title="Net present value ($ million)",
            scale=alt.Scale(padding=36),
            axis=alt.Axis(tickCount=8),
        ),
        color=alt.condition("datum.npv < 0", alt.value(RED), alt.value(BLUE)),
        tooltip=[
            alt.Tooltip("storage_year:N", title="Storage year"),
            alt.Tooltip("npv:Q", title="NPV ($ million)", format="+.1f"),
            alt.Tooltip("gap:Q", title="Winter minus summer price ($/MMBtu)", format="+.2f"),
        ],
    )
    # Every bar has a label, so that a year close to zero is not read as missing.
    label = alt.Text("npv:Q", format="+.1f")
    above = base.transform_filter("datum.npv >= 0").mark_text(align="left", dx=6)
    below = base.transform_filter("datum.npv < 0").mark_text(align="right", dx=-6)
    labels = [layer.encode(text=label, color=alt.value(INK)) for layer in (above, below)]
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=GRAY).encode(x="x:Q")
    bars = base.mark_bar(size=16, cornerRadiusEnd=4)
    return alt.layer(bars, zero, *labels).properties(height=460)
