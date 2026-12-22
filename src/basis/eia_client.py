"""Small client for the EIA open data API, version 2."""

import time

import requests

from basis.http_json import FetchError, get_json

BASE_URL = "https://api.eia.gov/v2"
PAUSE_SECONDS = 0.2  # EIA suspends keys that send requests too quickly
MAX_ROWS_PER_PAGE = 5000  # EIA's limit for one JSON answer


class EiaClient:
    def __init__(self, api_key, session=None, sleep=time.sleep):
        self._api_key = api_key
        self._session = session or requests.Session()
        self._sleep = sleep

    def get(self, route, params=None):
        """Return the "response" part of EIA's answer for one route."""
        self._sleep(PAUSE_SECONDS)
        query = {**(params or {}), "api_key": self._api_key}
        body = get_json(self._session, f"{BASE_URL}/{route}", query, route, self._sleep)
        try:
            return body["response"]
        except (KeyError, TypeError):
            raise FetchError(f"EIA sent an answer without the expected data for {route}") from None

    def get_series(self, series, start, page_size=MAX_ROWS_PER_PAGE):
        """Return every row of one series from start onward, oldest first."""
        rows = []
        while True:
            page = self.get(
                f"{series.source_route}/data",
                {
                    "frequency": series.frequency,
                    "data[0]": "value",
                    "facets[series][]": series.series_id,
                    "start": start,
                    "sort[0][column]": "period",
                    "sort[0][direction]": "asc",
                    "offset": len(rows),
                    "length": page_size,
                },
            )
            rows += page["data"]
            total = int(page["total"])
            if len(rows) >= total or not page["data"]:
                break
        if len(rows) != total:
            raise FetchError(f"{series.series_id}: got {len(rows)} rows but EIA reports {total}")
        return rows
