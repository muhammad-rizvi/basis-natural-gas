# Basis

A natural gas market dashboard and forecast built on public EIA and weather data.

Work in progress. So far this repository contains the project setup and a script that searches
the EIA catalog for the data series the project needs.

## Setup

Requires Python 3.11 or newer. Developed on 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
pytest
```

The tests run offline and need no API key.

## Find the EIA series

Copy `.env.example` to `.env`, add a free [EIA API key](https://www.eia.gov/opendata/), then run:

```bash
python -m basis.discover_eia
```

It prints the matching storage and Henry Hub series and saves nothing.
