"""The three things the assistant can do: read, forecast, and draw.

The model never touches the data. It asks for a tool by name, and the code here
decides whether to run it. Every result also comes back as evidence: the rows
the model was shown, which guardrails.py later compares with its answer.
"""

import contextlib
import json
import re
import threading
from dataclasses import dataclass, field

import duckdb
import pandas as pd

from basis import charts, config, forecast, transforms

MAX_ROWS = 60
MAX_SECONDS = 5

# The only tables SQL can reach, with what the model needs to know about them.
SQL_TABLES = {
    "storage_weekly": (
        "Gas in storage, one row per region and week. Bcf, except surplus_pct. "
        "surplus_bcf and surplus_pct compare level_bcf with five_year_avg_bcf."
    ),
    "degree_days_weekly": (
        "National weather demand, one row per week, in degree days (°F). hdd is heating, cdd is "
        "cooling. The anomaly is the gap to the 5-year trailing normal."
    ),
    "henry_hub_weekly": (
        "Henry Hub spot price, one row per week. henry_hub_avg is $/MMBtu. "
        "price_days is the number of trading days in the average."
    ),
    "market_weekly": (
        "The three tables above joined, one row per region and week. Weather and price are "
        "national and repeat for every region. Use it to compare storage with weather or price."
    ),
}
FORECAST_TABLES = ("forecast_next", "forecast_backtest")
REGIONS = [series.name for series in config.STORAGE_SERIES]

# These say when a number came out, not which week it describes.
NOT_PERIODS = {"release_date", "forecast_date", "report_due"}


def _tool(name, description, properties, required=()):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(required),
            },
        },
    }


SCHEMAS = [
    _tool(
        "query_gold_sql",
        "Run one read-only DuckDB SELECT on the weekly tables. The result must contain the week: "
        "select period_end, or min(period_end) and max(period_end) for a total or an average. "
        f"At most {MAX_ROWS} rows come back.",
        {"sql": {"type": "string", "description": "One SELECT statement"}},
        ["sql"],
    ),
    _tool(
        "get_forecast",
        "Forecast of the weekly net change in Lower 48 storage (Bcf), next to its baselines and "
        "its average miss. Without week_ending it returns the next report. With it, the "
        "backtest's forecast for that past week and what happened.",
        {
            "week_ending": {
                "type": "string",
                "description": "Only for a past week: a Friday, YYYY-MM-DD. "
                "Leave it out for the next report.",
            }
        },
    ),
    _tool(
        "make_chart",
        "Draw a chart for the user. storage: level against last year and the 5-year range. "
        "weather: net change with degree days. price: price against storage surplus, every week "
        "since 2015. forecast: past forecasts against what happened.",
        {
            "kind": {"type": "string", "enum": ["storage", "weather", "price", "forecast"]},
            "region": {
                "type": "string",
                "enum": REGIONS,
                "description": "Only for storage. The others are Lower 48.",
            },
            "weeks": {"type": "integer", "description": "How many weeks, 4 to 520. Default 52."},
        },
        ["kind"],
    ),
]


class ToolError(ValueError):
    """A request we refuse or cannot run. The model sees the message and can fix it."""


@dataclass
class EvidenceRow:
    """One row the model was shown."""

    tables: set
    values: dict

    @property
    def numbers(self):
        return [v for v in self.values.values() if isinstance(v, int | float)]

    @property
    def dates(self):
        return {v for v in self.values.values() if _is_date(v)}

    @property
    def periods(self):
        return {v for k, v in self.values.items() if k not in NOT_PERIODS and _is_date(v)}

    @property
    def regions(self):
        return {v for v in self.values.values() if v in REGIONS}


@dataclass
class ToolResult:
    content: dict  # what the model reads
    evidence: list = field(default_factory=list)
    sql: str | None = None
    chart: dict | None = None


def regions_in(text):
    """Return the storage regions a text names."""
    return {name for name in REGIONS if re.search(rf"\b{name}\b", text, re.IGNORECASE)}


def _is_date(value):
    return isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is not None


def _plain(value):
    """Turn a table value into something JSON can hold."""
    if not pd.api.types.is_scalar(value):
        return str(value)
    if pd.isna(value):
        return None
    if hasattr(value, "strftime"):
        return f"{value:%Y-%m-%d}"
    if isinstance(value, bool | str):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return int(number) if number.is_integer() else round(number, 3)


class GoldTools:
    def __init__(self, folder):
        self.tables = transforms.load(folder, list(SQL_TABLES))
        # Without them, get_forecast tells the user what to run.
        with contextlib.suppress(RuntimeError):
            self.tables |= transforms.load(folder, FORECAST_TABLES)
        self._db = _open_database({name: self.tables[name] for name in SQL_TABLES})

    def run(self, name, arguments):
        """Run one tool the model asked for. A mistake becomes a message it can act on."""
        actions = {
            "query_gold_sql": self.query_gold_sql,
            "get_forecast": self.get_forecast,
            "make_chart": self.make_chart,
        }
        try:
            if name not in actions:
                raise ToolError(f"There is no tool named {name}")
            try:
                return actions[name](**json.loads(arguments or "{}"))
            except (TypeError, json.JSONDecodeError):
                raise ToolError(f"The arguments for {name} do not match its description") from None
        except ToolError as error:
            return ToolResult({"error": str(error)})

    def query_gold_sql(self, sql):
        """Run one SELECT on the allowed tables.

        The database is a copy in memory with no access to files or the network,
        so even a query that slips past these checks has nothing to reach.
        """
        try:
            statements = duckdb.extract_statements(sql)
            if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
                raise ToolError("Only one SELECT statement is allowed")
            used = {name.lower() for name in self._db.get_table_names(sql)}
            if not used or not used <= set(SQL_TABLES):
                raise ToolError(f"Use only these tables: {', '.join(SQL_TABLES)}")
            columns, rows = self._select(sql)
        except duckdb.InterruptException:
            raise ToolError(f"The query took over {MAX_SECONDS} seconds") from None
        except duckdb.Error as error:
            raise ToolError(f"The query failed. {error}") from None

        shown = [dict(zip(columns, map(_plain, row), strict=True)) for row in rows[:MAX_ROWS]]
        evidence = [EvidenceRow(used, row) for row in shown]
        # An average over no rows comes back as one row of blanks.
        evidence = [row for row in evidence if any(v is not None for v in row.values.values())]
        if any(not row.periods for row in evidence):
            raise ToolError(
                "Every row must say which week it describes. Add period_end, or "
                "min(period_end) and max(period_end)"
            )
        content = {"rows": [row.values for row in evidence]}
        if not evidence:
            content["note"] = "No rows. The tables do not have this."
        if len(rows) > MAX_ROWS:
            content["note"] = f"Only the first {MAX_ROWS} rows are shown. There are more."
        return ToolResult(content, evidence, sql=sql)

    def _select(self, sql):
        timer = threading.Timer(MAX_SECONDS, self._db.interrupt)
        self._db.execute("BEGIN TRANSACTION READ ONLY")
        timer.start()
        try:
            result = self._db.execute(sql)
            return [column[0] for column in result.description], result.fetchmany(MAX_ROWS + 1)
        finally:
            timer.cancel()
            self._db.execute("ROLLBACK")

    def _forecasts(self):
        if any(name not in self.tables for name in FORECAST_TABLES):
            raise ToolError("There is no forecast yet. The user must run python -m basis.forecast")
        return self.tables["forecast_next"].iloc[0], self.tables["forecast_backtest"]

    def get_forecast(self, week_ending=None):
        upcoming, results = self._forecasts()
        # A model may name the coming week instead of leaving the date out.
        if not week_ending or week_ending == _plain(upcoming["period_end"]):
            row, table = upcoming, "forecast_next"
        else:
            past = results[results["period_end"].astype(str) == week_ending]
            if past.empty:
                raise ToolError(
                    f"No backtest forecast for {week_ending}. It covers Fridays from "
                    f"{results['period_end'].min():%Y-%m-%d} to "
                    f"{results['period_end'].max():%Y-%m-%d}. For the next report, call "
                    "get_forecast without week_ending"
                )
            row, table = past.iloc[0], "forecast_backtest"

        # Columns that used the week's real weather are left out: nobody has it in advance.
        columns = ["period_end", "forecast_date", *forecast.FORECASTS, "real_weather_days"]
        columns = [name for name in columns if not name.endswith("_actual_weather")]
        # The model repeats the names it sees, and "normal weather" is not what this is.
        chosen = {
            name.replace("normal_weather", "with_5yr_trailing_normal"): _plain(row[name])
            for name in columns
        }
        content = {
            "cite_as": f"[{table}, {chosen['period_end']}]",
            "unit": "Bcf, negative means gas leaves storage",
            "forecast": chosen,
            "note": "ridge_with_5yr_trailing_normal is the main forecast. It fills days without real "
            "weather with the 5-year trailing normal. five_year_avg_change and "
            "persistence (same as last week) are the baselines to quote next to it. "
            "An average_miss is how far the main forecast was off on average.",
        }
        if table == "forecast_backtest":
            chosen["net_change_bcf"] = _plain(row["net_change_bcf"])
            return ToolResult(content, [EvidenceRow({table}, chosen)])

        chosen["report_due"] = _plain(charts.storage_report_dates(row["period_end"])[0])
        chosen["days_in_week"] = 7
        months = (
            "nov_to_mar" if row["period_end"].month in forecast.HEATING_MONTHS else "apr_to_oct"
        )
        miss_name = f"average_miss_{months}_past_years"
        chosen[miss_name] = _plain(forecast.typical_miss(results, row))
        miss = results[["five_year_avg_change", "ridge_normal_weather"]]
        miss = miss.sub(results["net_change_bcf"], axis=0).abs().mean()
        backtest = {
            "first_week": _plain(results["period_end"].min()),
            "last_week": _plain(results["period_end"].max()),
            "weeks": len(results),
            "average_miss_ridge_with_5yr_trailing_normal": _plain(miss["ridge_normal_weather"]),
            "average_miss_five_year_avg_change": _plain(miss["five_year_avg_change"]),
        }
        cite_as = f"[forecast_backtest, {backtest['first_week']} to {backtest['last_week']}]"
        content["backtest"] = {"cite_as": cite_as, **backtest}
        return ToolResult(
            content,
            [EvidenceRow({table}, chosen), EvidenceRow({"forecast_backtest"}, backtest)],
        )

    def make_chart(self, kind, region=charts.LOWER_48, weeks=52):
        if region not in REGIONS or not isinstance(weeks, int) or not 4 <= weeks <= 520:
            raise ToolError(f"region must be one of {REGIONS} and weeks from 4 to 520")
        if kind != "storage" and region != charts.LOWER_48:
            raise ToolError("Only the storage chart can show a single region")
        if kind == "storage":
            table = "storage_weekly"
            rows = charts.region_history(self.tables[table], region, weeks)
            chart = charts.storage_chart(rows)
        elif kind == "weather":
            table = "market_weekly"
            rows = charts.region_history(self.tables[table], region, weeks)
            chart = charts.weather_chart(rows)
        elif kind == "price":
            table = "market_weekly"
            rows = charts.price_against_surplus(self.tables[table])
            chart = charts.price_chart(rows)
        elif kind == "forecast":
            table = "forecast_backtest"
            rows = self._forecasts()[1].tail(weeks)
            chart = charts.forecast_chart(rows)
        else:
            raise ToolError("kind must be storage, weather, price or forecast")
        title = f"{region}: {kind}"
        drawn = {
            "region": region,
            "first_week": _plain(rows["period_end"].min()),
            "last_week": _plain(rows["period_end"].max()),
            "weeks": len(rows),
        }
        cite_as = f"[{table}, {drawn['first_week']} to {drawn['last_week']}]"
        return ToolResult(
            {"cite_as": cite_as, "chart": title, **drawn, "note": "The user can see the chart."},
            [EvidenceRow({table}, drawn)],
            chart=chart.properties(title=title, width=800).to_dict(),
        )


def _open_database(tables):
    """Copy the tables into memory, then lock everything else out."""
    db = duckdb.connect(":memory:", config={"memory_limit": "512MB", "threads": 2})
    for name, table in tables.items():
        db.register("source", table)
        db.execute(f"CREATE TABLE {name} AS SELECT * FROM source")
        db.unregister("source")
    db.execute("SET python_enable_replacements = false")
    db.execute("SET enable_external_access = false")
    db.execute("SET lock_configuration = true")
    return db
