import json
from pathlib import Path

from basis import discover_eia
from basis.eia_client import BASE_URL, EiaClient
from fakes import FakeReply

FAKE_KEY = "not-a-real-key"
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "eia_catalog.json").read_text())


class FakeEia:
    """Stands in for requests.Session and answers from the fixture."""

    def get(self, url, params, timeout):
        route = url.removeprefix(BASE_URL + "/")
        if not route.endswith("/data"):
            return FakeReply({"response": FIXTURE["pages"][route]})
        rows = sorted(
            FIXTURE["rows"][params["facets[series][]"]],
            key=lambda row: row["period"],
            reverse=params["sort[0][direction]"] == "desc",
        )
        body = {"total": str(len(rows)), "data": rows[: params["length"]]}
        return FakeReply({"response": body})


def make_client(session):
    return EiaClient(FAKE_KEY, session=session, sleep=lambda seconds: None)


def test_walk_finds_datasets_at_every_depth():
    datasets = discover_eia.find_datasets(make_client(FakeEia()), "natural-gas")
    assert [d["route"] for d in datasets] == [
        "natural-gas/fake-storage/by-week",
        "natural-gas/fake-storage/by-month",
        "natural-gas/fake-prices",
    ]


def test_only_datasets_with_the_right_word_and_frequency_match():
    datasets = discover_eia.find_datasets(make_client(FakeEia()), "natural-gas")
    matches = discover_eia.matching_datasets(datasets, "storage", "weekly")
    assert [d["route"] for d in matches] == ["natural-gas/fake-storage/by-week"]


def test_report_shows_candidates_with_dates_units_and_no_key(capsys):
    assert discover_eia.discover(make_client(FakeEia())) is True
    report = capsys.readouterr().out
    assert "series: FAKE_EAST" in report
    assert "weekly rows: 3, 2020-01-03 to 2020-01-17" in report
    assert "latest value: 8 BCF" in report
    assert "series: FAKE_HH_DAILY" in report
    assert "FAKE_OTHER" not in report
    assert "FAKE_HH_MONTHLY" not in report
    assert FAKE_KEY not in report


def test_no_match_is_reported_as_a_failure(capsys):
    assert discover_eia.print_candidates(None, "Nothing", [], "weekly") == 0
    assert "Nothing matched" in capsys.readouterr().out
