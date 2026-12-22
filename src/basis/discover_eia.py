"""Phase 1a: search the EIA API catalog for the series Basis needs.

Run with: python -m basis.discover_eia

This only reads and prints. It saves nothing, and no dataset route or series ID
is written in this file: every one it prints came from EIA's own answer.
"""

import sys
import time

import requests

from basis import config

BASE_URL = "https://api.eia.gov/v2"
START_ROUTE = "natural-gas"
PAUSE_SECONDS = 0.2  # EIA suspends keys that send requests too quickly
TIMEOUT_SECONDS = 30


class EiaError(RuntimeError):
    """A failed EIA request, described without the API key."""


class EiaClient:
    def __init__(self, api_key, session=None, pause=PAUSE_SECONDS):
        self._api_key = api_key
        self._session = session or requests.Session()
        self._pause = pause

    def get(self, route, params=None):
        """Return the "response" part of EIA's answer for one route."""
        time.sleep(self._pause)
        url = f"{BASE_URL}/{route}"
        query = {**(params or {}), "api_key": self._api_key}
        # The key travels in the URL, and requests puts the URL in its error
        # messages. "from None" and our own wording keep it off the screen.
        try:
            reply = self._session.get(url, params=query, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as error:
            raise EiaError(f"Could not reach EIA for {route} ({type(error).__name__})") from None
        if reply.status_code != 200:
            raise EiaError(f"EIA answered HTTP {reply.status_code} for {route}")
        try:
            return reply.json()["response"]
        except (ValueError, KeyError, TypeError):
            raise EiaError(f"EIA sent an answer without the expected data for {route}") from None


def find_datasets(client, route, title=""):
    """Walk the catalog from route and return every dataset below it.

    A catalog page lists child "routes". A page without them is a dataset.
    """
    page = client.get(route)
    if page.get("routes"):
        found = []
        for child in page["routes"]:
            child_title = " > ".join(filter(None, [title, child.get("name") or child["id"]]))
            found += find_datasets(client, f"{route}/{child['id']}", child_title)
        return found
    return [
        {
            "route": route,
            "title": title or page.get("name", ""),
            "description": page.get("description") or "",
            "frequencies": [f["id"] for f in page.get("frequency", [])],
            "facets": [f["id"] for f in page.get("facets", [])],
            "columns": list(page.get("data", {})),
            "start": page.get("startPeriod"),
            "end": page.get("endPeriod"),
        }
    ]


def matching_datasets(datasets, word, frequency):
    """Keep datasets that offer this frequency and mention this word."""
    return [
        d
        for d in datasets
        if frequency in d["frequencies"]
        and word in f"{d['route']} {d['title']} {d['description']}".lower()
    ]


def list_series(client, dataset, name_contains=""):
    """List the dataset's series whose name contains the given text."""
    if "series" not in dataset["facets"]:
        return []
    facets = client.get(f"{dataset['route']}/facet/series")["facets"]
    return [f for f in facets if name_contains in (f.get("name") or "").lower()]


def series_coverage(client, dataset, series_id, frequency):
    """Return the row count and the first and last rows of one series."""
    params = {"frequency": frequency, "facets[series][]": series_id, "length": 1}
    for number, column in enumerate(dataset["columns"]):
        params[f"data[{number}]"] = column
    params["sort[0][column]"] = "period"
    route = f"{dataset['route']}/data"
    newest = client.get(route, {**params, "sort[0][direction]": "desc"})
    if not newest["data"]:
        return None
    oldest = client.get(route, {**params, "sort[0][direction]": "asc"})
    return {
        "rows": int(newest["total"]),
        "first": oldest["data"][0],
        "last": newest["data"][0],
    }


def print_candidates(client, heading, datasets, frequency, name_contains=""):
    """Print every matching series. Return how many were found."""
    print(f"\n=== {heading} ===")
    count = 0
    for dataset in datasets:
        print(f"\nroute: {dataset['route']}  ({dataset['title']})")
        print(f"  facets: {', '.join(dataset['facets'])}")
        print(f"  value columns: {', '.join(dataset['columns'])}")
        for series in list_series(client, dataset, name_contains):
            coverage = series_coverage(client, dataset, series["id"], frequency)
            if coverage is None:
                continue
            count += 1
            last = coverage["last"]
            print(f"\n  series: {series['id']}")
            print(f"    name: {series.get('name')}")
            print(
                f"    {frequency} rows: {coverage['rows']}, "
                f"{coverage['first']['period']} to {last['period']}"
            )
            for column in dataset["columns"]:
                units = last.get(f"{column}-units") or last.get("units") or "units not given"
                print(f"    latest {column}: {last.get(column)} {units}")
    if count == 0:
        print("  Nothing matched. Check the dataset list above before choosing.")
    return count


def discover(client):
    """Print the catalog and both candidate lists. Return True if both have some."""
    datasets = find_datasets(client, START_ROUTE)
    print(f"=== All {len(datasets)} datasets under {START_ROUTE} ===")
    for d in datasets:
        frequencies = ", ".join(d["frequencies"])
        print(f"{d['route']}  [{frequencies}]  {d['title']}  ({d['start']} to {d['end']})")

    storage = print_candidates(
        client,
        "Candidates: weekly gas storage",
        matching_datasets(datasets, "storage", "weekly"),
        "weekly",
    )
    price = print_candidates(
        client,
        "Candidates: daily Henry Hub price",
        matching_datasets(datasets, "price", "daily"),
        "daily",
        name_contains="henry hub",
    )
    print(f"\nFound {storage} storage and {price} Henry Hub candidates. Nothing was saved.")
    return storage > 0 and price > 0


def main():
    print("Reading the EIA catalog. This can take a minute.", flush=True)
    try:
        found_both = discover(EiaClient(config.get_eia_api_key()))
    except RuntimeError as error:  # includes EiaError and a missing key
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0 if found_both else 1


if __name__ == "__main__":
    sys.exit(main())
