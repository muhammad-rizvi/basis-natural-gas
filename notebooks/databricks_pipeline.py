# Databricks notebook source
# MAGIC %md
# MAGIC # Basis: bronze to silver to gold in PySpark
# MAGIC
# MAGIC The same steps as `src/basis/transforms.py`, written for Spark. A test runs both on
# MAGIC the same data and compares every value.
# MAGIC
# MAGIC To run it on Databricks:
# MAGIC 1. Add this repository as a Git folder and open this notebook from it.
# MAGIC 2. Upload the folders inside `data/bronze` to a volume.
# MAGIC 3. Put the volume's path in the `bronze_path` box and choose Run all.

# COMMAND ----------

# MAGIC %pip install -q python-dotenv

# COMMAND ----------

import os
import sys

from pyspark.sql import functions as F
from pyspark.sql.window import Window

# Only Databricks defines dbutils. There, the notebook runs from its own folder.
ON_DATABRICKS = "dbutils" in globals()
if ON_DATABRICKS:
    sys.path.append(os.path.abspath("../src"))

from basis import config
from basis.transforms import market_holidays

FRIDAY = 6  # Spark counts days of the week from Sunday = 1

# COMMAND ----------

# MAGIC %md
# MAGIC ## Silver: one typed row per record
# MAGIC A revised number gets the day we first saw it as its release date.

# COMMAND ----------


def latest_versions(rows, keys, values):
    history = Window.partitionBy(*keys).orderBy("ingested_at")
    changed = F.lit(False)
    for column in values:
        changed = changed | ~F.col(column).eqNullSafe(F.lag(column).over(history))
    is_first = F.row_number().over(history) == 1
    newest_first = Window.partitionBy(*keys).orderBy(F.desc("ingested_at"))
    return (
        rows.withColumn("period_end", F.to_date("period_end"))
        .withColumn("release_date", F.to_date("release_date"))
        # The first ten characters of ingested_at are its UTC date.
        .withColumn("downloaded", F.to_date(F.substring("ingested_at", 1, 10)))
        .withColumn("new_version", F.when(~is_first & changed, 1).otherwise(0))
        .withColumn("version", F.sum("new_version").over(history))
        .withColumn("first_seen", F.min("downloaded").over(Window.partitionBy(*keys, "version")))
        .withColumn("newest", F.row_number().over(newest_first))
        .filter("newest = 1")
        .withColumn("revised", F.col("version") > 0)
        .withColumn(
            "release_date",
            F.when(F.col("revised"), F.greatest("release_date", "first_seen")).otherwise(
                F.col("release_date")
            ),
        )
    )


def lookup(pairs):
    """Turn a Python dictionary into a Spark map column."""
    return F.create_map(*[F.lit(item) for pair in pairs.items() for item in pair])


def silver_storage(raw):
    names = lookup({s.series_id: s.name for s in config.STORAGE_SERIES})
    return latest_versions(raw, ["series_id", "period_end"], ["value"]).select(
        names[F.col("series_id")].alias("region"),
        "period_end",
        "release_date",
        F.col("value").cast("double").alias("level_bcf"),
        "revised",
        "series_id",
    )


def silver_henry_hub(raw):
    closed = [day.date() for day in market_holidays()]
    return latest_versions(raw, ["series_id", "period_end"], ["value"]).select(
        "period_end",
        "release_date",
        F.col("value").cast("double").alias("price_usd_mmbtu"),
        F.col("period_end").isin(closed).alias("market_closed"),
        "revised",
        "series_id",
    )


def silver_weather(raw):
    weights = lookup(config.city_weights())
    return latest_versions(raw, ["city", "period_end"], ["high_f", "low_f"]).select(
        "city",
        "period_end",
        "release_date",
        "hdd",
        "cdd",
        weights[F.col("city")].alias("weight"),
        "revised",
    )


# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: one row per week
# MAGIC Every release date is the latest among the row's inputs, so no average can hide a
# MAGIC number from the future.

# COMMAND ----------


def same_date_in_prior_years(weeks, daily, by):
    years = F.explode(F.sequence(F.lit(1), F.lit(config.TRAILING_YEARS)))
    keys = weeks.select(*by, "period_end", years.alias("years_ago")).withColumn(
        "date", F.expr("add_months(period_end, -12 * years_ago)")
    )
    return keys.join(daily.withColumnRenamed("period_end", "date"), [*by, "date"], "left")


def daily_storage(storage):
    weeks = Window.partitionBy("region").orderBy("period_end")
    pairs = (
        storage.withColumn("next_level", F.lead("level_bcf").over(weeks))
        .withColumn("next_release", F.lead("release_date").over(weeks))
        .withColumn("next_period", F.lead("period_end").over(weeks))
        .withColumn("n", F.explode(F.sequence(F.lit(0), F.lit(6))))
        # Never draw a line across a missing week.
        .filter("n = 0 OR datediff(next_period, period_end) = 7")
    )
    line = F.col("level_bcf") + F.col("n") * (F.col("next_level") - F.col("level_bcf")) / 7
    return pairs.select(
        "region",
        F.expr("date_add(period_end, n)").alias("period_end"),
        F.when(F.col("n") == 0, F.col("level_bcf")).otherwise(line).alias("level_bcf"),
        F.when(F.col("n") == 0, F.col("release_date"))
        .otherwise(F.greatest("release_date", "next_release"))
        .alias("release_date"),
    ).filter("level_bcf IS NOT NULL")


def only_if_complete(column):
    """Blank out an average that has fewer than five years behind it."""
    return F.when(F.col("years") == config.TRAILING_YEARS, F.col(column))


def gold_storage(storage):
    weeks = storage.select("region", "period_end", "release_date", "level_bcf")
    last_week = weeks.select(
        "region",
        F.date_add("period_end", 7).alias("period_end"),
        F.col("level_bcf").alias("last_week_bcf"),
        F.col("release_date").alias("last_week_release"),
    )
    averages = (
        same_date_in_prior_years(weeks, daily_storage(weeks), ["region"])
        .groupBy("region", "period_end")
        .agg(
            F.max(F.when(F.col("years_ago") == 1, F.col("level_bcf"))).alias("year_ago_bcf"),
            F.avg("level_bcf").alias("avg"),
            F.min("level_bcf").alias("min"),
            F.max("level_bcf").alias("max"),
            F.count("level_bcf").alias("years"),
            F.max("release_date").alias("prior_release"),
        )
    )
    return (
        weeks.join(last_week, ["region", "period_end"], "left")
        .join(averages, ["region", "period_end"])
        .withColumn("net_change_bcf", F.col("level_bcf") - F.col("last_week_bcf"))
        .withColumn("vs_year_ago_bcf", F.col("level_bcf") - F.col("year_ago_bcf"))
        .withColumn("five_year_avg_bcf", only_if_complete("avg"))
        .withColumn("five_year_min_bcf", only_if_complete("min"))
        .withColumn("five_year_max_bcf", only_if_complete("max"))
        .withColumn("surplus_bcf", F.col("level_bcf") - F.col("five_year_avg_bcf"))
        .withColumn("surplus_pct", 100 * F.col("surplus_bcf") / F.col("five_year_avg_bcf"))
        # greatest() skips blanks, for weeks without enough history.
        .withColumn(
            "release_date", F.greatest("release_date", "last_week_release", "prior_release")
        )
        .select(
            "region",
            "period_end",
            "release_date",
            "level_bcf",
            "net_change_bcf",
            "year_ago_bcf",
            "vs_year_ago_bcf",
            "five_year_avg_bcf",
            "five_year_min_bcf",
            "five_year_max_bcf",
            "surplus_bcf",
            "surplus_pct",
        )  # fmt: skip
    )


def gold_degree_days(weather):
    national = (
        weather.groupBy("period_end")
        .agg(
            F.sum(F.col("hdd") * F.col("weight")).alias("hdd"),
            F.sum(F.col("cdd") * F.col("weight")).alias("cdd"),
            F.max("release_date").alias("release_date"),
            F.count("hdd").alias("cities"),
        )
        .filter(F.col("cities") == len(config.CITIES))
    )
    totals = (
        national.withColumn("n", F.explode(F.sequence(F.lit(0), F.lit(6))))
        .withColumn("period_end", F.expr("date_add(period_end, n)"))
        .groupBy("period_end")
        .agg(
            F.sum("hdd").alias("hdd"),
            F.sum("cdd").alias("cdd"),
            F.max("release_date").alias("release_date"),
            F.count("hdd").alias("days"),
        )
        .filter("days = 7")
        .drop("days")
    )
    weeks = totals.filter(F.dayofweek("period_end") == FRIDAY)
    trailing_normal = (
        same_date_in_prior_years(weeks, totals, [])
        .groupBy("period_end")
        .agg(
            F.avg("hdd").alias("hdd_avg"),
            F.avg("cdd").alias("cdd_avg"),
            F.count("hdd").alias("years"),
            F.max("release_date").alias("prior_release"),
        )
    )
    return (
        weeks.join(trailing_normal, "period_end")
        .withColumn("hdd_5yr_trailing_normal", only_if_complete("hdd_avg"))
        .withColumn("cdd_5yr_trailing_normal", only_if_complete("cdd_avg"))
        .select(
            "period_end",
            F.greatest("release_date", "prior_release").alias("release_date"),
            "hdd",
            "hdd_5yr_trailing_normal",
            (F.col("hdd") - F.col("hdd_5yr_trailing_normal")).alias("hdd_anomaly"),
            "cdd",
            "cdd_5yr_trailing_normal",
            (F.col("cdd") - F.col("cdd_5yr_trailing_normal")).alias("cdd_anomaly"),
        )
    )


def gold_henry_hub(henry_hub):
    newest = henry_hub.agg(F.max("period_end").alias("newest"))
    # The Friday on or after each day.
    friday = F.next_day(F.date_sub("period_end", 1), "Fri")
    return (
        henry_hub.withColumn("week", friday)
        .crossJoin(newest)
        .filter(~F.col("market_closed") & (F.col("week") <= F.col("newest")))
        .groupBy(F.col("week").alias("period_end"))
        .agg(
            F.max("release_date").alias("release_date"),
            F.avg("price_usd_mmbtu").alias("henry_hub_avg"),
            F.count("price_usd_mmbtu").alias("price_days"),
        )
    )


def gold_market(storage, degree_days, henry_hub):
    return (
        storage.join(degree_days.withColumnRenamed("release_date", "weather_release"), "period_end")
        .join(henry_hub.withColumnRenamed("release_date", "price_release"), "period_end")
        .withColumn("release_date", F.greatest("release_date", "weather_release", "price_release"))
        .drop("weather_release", "price_release")
    )


def build_silver(raw_storage, raw_henry_hub, raw_weather):
    return {
        "storage": silver_storage(raw_storage),
        "henry_hub": silver_henry_hub(raw_henry_hub),
        "weather": silver_weather(raw_weather),
    }


def build_gold(silver):
    storage = gold_storage(silver["storage"])
    degree_days = gold_degree_days(silver["weather"])
    henry_hub = gold_henry_hub(silver["henry_hub"])
    return {
        "storage_weekly": storage,
        "degree_days_weekly": degree_days,
        "henry_hub_weekly": henry_hub,
        "market_weekly": gold_market(storage, degree_days, henry_hub),
    }


# COMMAND ----------

# MAGIC %md
# MAGIC ## Run
# MAGIC The gold tables are saved under `basis_gold` in the current catalog.

# COMMAND ----------

if ON_DATABRICKS:
    dbutils.widgets.text("bronze_path", "/Volumes/workspace/default/basis/bronze")
    bronze_path = dbutils.widgets.get("bronze_path")
    raw = [
        spark.read.parquet(f"{bronze_path}/{name}")
        for name in ("eia_storage", "eia_henry_hub", "weather")
    ]
    gold = build_gold(build_silver(*raw))
    spark.sql("CREATE SCHEMA IF NOT EXISTS basis_gold")
    for name, table in gold.items():
        table.write.mode("overwrite").saveAsTable(f"basis_gold.{name}")
    display(spark.table("basis_gold.storage_weekly").orderBy(F.desc("period_end"), "region"))
