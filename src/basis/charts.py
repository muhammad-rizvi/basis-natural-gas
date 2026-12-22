"""Phase 3: the numbers and charts behind the dashboard.

Every function takes gold tables and returns a table or a chart, so it can be
tested without opening the app. dashboard/app.py only arranges them on a page.
"""

from datetime import date, timedelta

import altair as alt
import pandas as pd

from basis import release_dates

LOWER_48 = "Lower 48"
WEEKS_PER_YEAR = 52

BLUE = "#257de0"
ORANGE = "#f47230"
GREEN = "#00b894"
GRAY = "#8a8a8a"
LIGHT_GRAY = "#d5d5d5"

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
            ("5-year range", LIGHT_GRAY),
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
            ("Net change in storage (Bcf)", LIGHT_GRAY),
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
    colors = _colors([("What happened", LIGHT_GRAY), *lines.values()])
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
    kinds = {"Earlier weeks": LIGHT_GRAY, "Past 52 weeks": BLUE, "Newest week": ORANGE}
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
        .mark_circle(size=220 if kind == "Newest week" else 70, opacity=1, stroke="white")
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
