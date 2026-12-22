"""Check that the PySpark notebook and the pandas code give the same tables."""

import importlib.util

import pandas as pd
import pytest

import made_up_bronze as made_up
from basis import config, transforms

pytest.importorskip("pyspark", reason="needs PySpark and Java, which CI has")


@pytest.fixture(scope="module")
def spark():
    from pyspark.sql import SparkSession

    session = (
        SparkSession.builder.master("local[2]")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    yield session
    session.stop()


@pytest.fixture(scope="module")
def notebook():
    path = config.PROJECT_ROOT / "notebooks" / "databricks_pipeline.py"
    spec = importlib.util.spec_from_file_location("databricks_pipeline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bronze_with_awkward_rows():
    """Add a revision, a rule change, a blank price and a missing week."""
    storage = made_up.storage()
    storage = storage[storage["period_end"] != "2013-05-10"]
    revised = storage.tail(1).assign(value="1", ingested_at=made_up.SECOND_DOWNLOAD)
    relabeled = (
        storage.tail(3).head(1).assign(release_date_rule="new", ingested_at=made_up.SECOND_DOWNLOAD)
    )
    prices = made_up.henry_hub()
    prices.loc[prices["period_end"] == "2016-03-04", "value"] = None
    return pd.concat([storage, revised, relabeled]), prices, made_up.weather()


def test_spark_matches_pandas(spark, notebook, tmp_path):
    raw = bronze_with_awkward_rows()
    frames = []
    for name, table in zip(["storage", "henry_hub", "weather"], raw, strict=True):
        table.to_parquet(tmp_path / f"{name}.parquet", index=False)
        frames.append(spark.read.parquet(str(tmp_path / f"{name}.parquet")))
    silver = transforms.build_silver(*raw)
    spark_silver = notebook.build_silver(*frames)
    assert silver["storage"]["revised"].sum() == 1

    expected = {**silver, **transforms.build_gold(silver)}
    actual = {**spark_silver, **notebook.build_gold(spark_silver)}
    for name, table in expected.items():
        keys = [c for c in ("region", "city", "period_end") if c in table]
        result = actual[name].toPandas()
        for column in ("period_end", "release_date"):
            result[column] = pd.to_datetime(result[column])
        pd.testing.assert_frame_equal(
            result[table.columns].sort_values(keys).reset_index(drop=True),
            table.sort_values(keys).reset_index(drop=True),
            check_dtype=False,
            rtol=1e-9,
        )
