"""Paths, environment variables, and constants shared across Basis."""

import os
from pathlib import Path

from dotenv import load_dotenv

# src/basis/config.py is two folders below the repository root.
# This relies on the editable install (pip install -e) used in the README and CI.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"

# Heating and cooling degree days are measured from this temperature.
DEGREE_DAY_BASE_F = 65.0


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
