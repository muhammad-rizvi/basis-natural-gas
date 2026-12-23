"""Paths, environment variables, and constants shared across Basis."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# src/basis/config.py is two folders below the repository root.
# This relies on the editable install (pip install -e) used in the README and CI.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Your own downloads go to data/, which git ignores. The weekly refresh on GitHub
# sets BASIS_DATA_DIR to published/, which is in git so the public app can read it.
DATA_DIR = PROJECT_ROOT / os.environ.get("BASIS_DATA_DIR", "data")
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
GOLD_DIR = DATA_DIR / "gold"
AGENT_DIR = DATA_DIR / "agent"
PUBLISHED_GOLD_DIR = PROJECT_ROOT / "published" / "gold"

# Storage, prices and weather all start here. The first weekly storage change
# is for the week ending 2010-01-08, so weather from January 1 covers it.
START_DATE = "2010-01-01"

# Heating and cooling degree days are measured from this temperature.
DEGREE_DAY_BASE_F = 65.0


@dataclass(frozen=True)
class EiaSeries:
    """Data dictionary entry for one EIA series."""

    series_id: str
    name: str
    unit: str  # as EIA writes it in each row; ingestion stops if it changes
    frequency: str
    source_route: str
    description: str


def _storage(area, name, description):
    return EiaSeries(
        series_id=f"NW2_EPG0_SWO_{area}_BCF",
        name=name,
        unit="BCF",
        frequency="weekly",
        source_route="natural-gas/stor/wkly",
        description=description,
    )


# Chosen from the output of basis.discover_eia and approved on 2026-12-22.
# Storage is working gas in underground storage, in billion cubic feet, as of
# the Friday in period_end.
STORAGE_SERIES = (
    _storage("R48", "Lower 48", "Total for the Lower 48 states"),
    _storage("R31", "East", "East region"),
    _storage("R32", "Midwest", "Midwest region"),
    _storage("R33", "South Central", "South Central region, salt and nonsalt together"),
    _storage("R34", "Mountain", "Mountain region"),
    _storage("R35", "Pacific", "Pacific region"),
)

HENRY_HUB_SERIES = EiaSeries(
    series_id="RNGWHHD",
    name="Henry Hub spot price",
    unit="$/MMBTU",
    frequency="daily",
    source_route="natural-gas/pri/fut",
    description="Dollars per million Btu. Trading days only: weekends and holidays have no row.",
)

# Trading days that EIA lists without a price. We checked each one and leave it
# blank. A blank day that is not listed here fails the quality report.
KNOWN_BLANK_PRICES = ("2018-01-05",)


@dataclass(frozen=True)
class City:
    """One weather location. The point is the approximate city center."""

    name: str
    latitude: float
    longitude: float
    timezone: str
    metro_population: int


# Population is the 2020 Census count for the metropolitan area, from
# http://www.newgeography.com/files/2020census-major-metro.pdf
# These six were picked to cover the main U.S. climates, not every gas user.
CITIES = (
    City("New York", 40.7128, -74.0060, "America/New_York", 20_140_470),
    City("Los Angeles", 34.0522, -118.2437, "America/Los_Angeles", 13_200_998),
    City("Chicago", 41.8781, -87.6298, "America/Chicago", 9_618_502),
    City("Houston", 29.7604, -95.3698, "America/Chicago", 7_122_240),
    City("Atlanta", 33.7490, -84.3880, "America/New_York", 6_089_815),
    City("Minneapolis", 44.9778, -93.2650, "America/Chicago", 3_690_261),
)

# ERA5 weather arrives about 5 days late. Two more days make sure the last day
# we ask for is complete.
WEATHER_DELAY_DAYS = 7

# The first days of ERA5 are preliminary, and the final values follow about three
# months later. Each run asks for this many past days again to pick those up.
WEATHER_RECHECK_DAYS = 120

# The 5-year average for storage and the 5-year trailing normal for degree days
# both use the same calendar date in this many earlier years, like EIA's report.
TRAILING_YEARS = 5


def city_weights() -> dict[str, float]:
    """Return each city's share of the six metro populations. They add up to 1."""
    total = sum(city.metro_population for city in CITIES)
    return {city.name: city.metro_population / total for city in CITIES}


def get_eia_api_key() -> str:
    """Return the EIA API key from the environment, or from a local .env file.

    The key is read when this is called, not when the module is imported, so
    tests and CI work without one. A real environment variable wins over .env.
    """
    load_dotenv(PROJECT_ROOT / ".env")
    key = os.environ.get("EIA_API_KEY", "").strip()
    if not key:
        raise RuntimeError("EIA_API_KEY is not set. Copy .env.example to .env and add your key.")
    return key


# The assistant talks to any OpenAI-compatible API. These defaults are Google's
# free plan, checked on 2026-12-22. Each one can be replaced in .env.
LLM_DEFAULTS = {
    "LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai",
    "SMALL_MODEL": "gemini-3.5-flash-lite",
    "FRONTIER_MODEL": "gemini-3.8-flash",
    "EMBEDDING_MODEL": "gemini-embedding-001",
}

# Dollars per million tokens (input, output) on Google's PAID plan, from
# https://ai.google.dev/gemini-api/docs/pricing, read on 2026-12-22. The free
# plan charges nothing. We use these only to estimate what an answer would cost.
# gemini-3.8-flash is the price from January 1, 2027. Until then it is half that.
LLM_PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-embedding-001": (0.15, 0.0),
}


@dataclass(frozen=True)
class LlmSettings:
    base_url: str
    api_key: str = field(repr=False)  # so that printing the settings never shows it
    small_model: str
    frontier_model: str
    embedding_model: str


def get_llm_settings() -> LlmSettings:
    """Return the assistant's settings from the environment, or from .env."""
    load_dotenv(PROJECT_ROOT / ".env")
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("LLM_API_KEY is not set. Add it to .env. See docs/assistant.md.")
    chosen = {
        name: os.environ.get(name, "").strip() or default for name, default in LLM_DEFAULTS.items()
    }
    return LlmSettings(
        base_url=chosen["LLM_BASE_URL"].rstrip("/"),
        api_key=key,
        small_model=chosen["SMALL_MODEL"],
        frontier_model=chosen["FRONTIER_MODEL"],
        embedding_model=chosen["EMBEDDING_MODEL"],
    )
