"""The data that the public app reads, and the package versions it runs with."""

import re
import tomllib
from datetime import timedelta

import pandas as pd

from basis import config, quality, release_dates, transforms

PUBLISHED = config.PUBLISHED_GOLD_DIR.parent


def test_published_tables_come_from_the_published_downloads_and_pass_every_check():
    silver = transforms.build_silver(*transforms.read_bronze(PUBLISHED / "bronze"))
    gold = transforms.build_gold(silver)
    for name, table in transforms.load(config.PUBLISHED_GOLD_DIR, list(gold)).items():
        pd.testing.assert_frame_equal(table, gold[name], check_dtype=False)
    # Judged on the day of its own newest report, so this test does not fail with age.
    newest = silver["storage"]["release_date"].max().date()
    failed = [r for r in quality.run_checks(silver, gold, newest) if not r.passed]
    assert not failed


def test_the_published_forecast_was_made_before_its_report():
    tables = transforms.load(config.PUBLISHED_GOLD_DIR, ["forecast_next", "storage_weekly"])
    upcoming = tables["forecast_next"].iloc[0]
    week = upcoming["period_end"]
    assert week == tables["storage_weekly"]["period_end"].max() + timedelta(days=7)
    release, _ = release_dates.storage_release(week.date(), is_region=False)
    assert upcoming["forecast_date"].date() < release


def test_pinned_packages_match_pyproject():
    project = tomllib.loads((config.PROJECT_ROOT / "pyproject.toml").read_text())["project"]
    lines = (config.PROJECT_ROOT / "requirements.txt").read_text().splitlines()
    pinned = [line for line in lines if line and not line.startswith(("#", "-e"))]
    assert all(re.fullmatch(r"[\w-]+==[\d.]+", line) for line in pinned)
    assert [line.split("==")[0] for line in pinned] == project["dependencies"]
