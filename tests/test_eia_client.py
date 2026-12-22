import pytest
import requests

from basis import config
from basis.eia_client import EiaClient
from basis.http_json import RETRY_WAITS_SECONDS, FetchError, get_json
from fakes import FakeReply, ScriptedSession

FAKE_KEY = "not-a-real-key"


def no_sleep(seconds):
    pass


def test_temporary_failures_are_retried_with_longer_waits():
    waits = []
    session = ScriptedSession(requests.ConnectionError(), FakeReply({}, 503), FakeReply({"ok": 1}))
    assert get_json(session, "https://example.test", {}, "test", waits.append) == {"ok": 1}
    assert waits == list(RETRY_WAITS_SECONDS[:2])


def test_a_rate_limit_waits_a_full_minute():
    waits = []
    session = ScriptedSession(FakeReply({}, 429), FakeReply({"ok": 1}))
    get_json(session, "https://example.test", {}, "test", waits.append)
    assert waits == [60]


def test_a_rejected_request_is_not_retried():
    session = ScriptedSession(FakeReply({}, 403))
    with pytest.raises(FetchError, match="403"):
        get_json(session, "https://example.test", {}, "test", no_sleep)
    assert len(session.requests) == 1


def test_retries_stop_and_give_the_reason():
    tries = len(RETRY_WAITS_SECONDS) + 1
    session = ScriptedSession(*[FakeReply({"reason": "limit reached"}, 429)] * tries)
    with pytest.raises(FetchError, match="limit reached"):
        get_json(session, "https://example.test", {}, "test", no_sleep)
    assert len(session.requests) == tries


@pytest.mark.parametrize(
    "reply",
    [
        requests.ConnectionError(f"https://example.test/?api_key={FAKE_KEY}"),
        requests.TooManyRedirects(f"https://example.test/?api_key={FAKE_KEY}"),
        FakeReply({}, 403),
        FakeReply({"error": "no data"}),
    ],
)
def test_errors_and_messages_never_contain_the_key(reply, capsys):
    session = ScriptedSession(*[reply] * 5)
    with pytest.raises(FetchError) as caught:
        EiaClient(FAKE_KEY, session, no_sleep).get("natural-gas")
    assert FAKE_KEY not in str(caught.value) + capsys.readouterr().out
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


def page(rows, total):
    return FakeReply({"response": {"total": str(total), "data": rows}})


def test_long_series_are_read_page_by_page():
    session = ScriptedSession(page([1, 2], 3), page([3], 3))
    client = EiaClient(FAKE_KEY, session, no_sleep)
    rows = client.get_series(config.HENRY_HUB_SERIES, "2010-01-01", page_size=2)
    assert rows == [1, 2, 3]
    assert [r["offset"] for r in session.requests] == [0, 2]


def test_a_short_download_is_an_error():
    client = EiaClient(FAKE_KEY, ScriptedSession(page([1], 3), page([], 3)), no_sleep)
    with pytest.raises(FetchError, match="got 1 rows"):
        client.get_series(config.HENRY_HUB_SERIES, "2010-01-01")
