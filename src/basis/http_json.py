"""Download JSON, retrying the failures that tend to fix themselves."""

import time

import requests

TIMEOUT_SECONDS = 60
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
RETRY_WAITS_SECONDS = (2, 10, 30, 60)
# HTTP 429 means too many requests. Open-Meteo counts them per minute, so a
# shorter wait only fails again.
RATE_LIMIT_STATUS = 429
RATE_LIMIT_WAIT_SECONDS = 60


class FetchError(RuntimeError):
    """A failed download, described without the URL because it can hold a key."""


def get_json(session, url, params, label, sleep=time.sleep):
    """Return the parsed JSON body, or raise FetchError naming only the label."""
    for wait in (*RETRY_WAITS_SECONDS, None):
        try:
            reply = session.get(url, params=params, timeout=TIMEOUT_SECONDS)
        except (requests.ConnectionError, requests.Timeout) as error:
            problem = f"Could not reach the server for {label} ({type(error).__name__})"
        except requests.RequestException as error:
            raise FetchError(f"Request failed for {label} ({type(error).__name__})") from None
        else:
            if reply.status_code == 200:
                try:
                    return reply.json()
                except ValueError:
                    raise FetchError(f"The answer for {label} was not JSON") from None
            problem = f"HTTP {reply.status_code} for {label}{_reason(reply)}"
            if reply.status_code not in RETRY_STATUS_CODES:
                raise FetchError(problem)
            if reply.status_code == RATE_LIMIT_STATUS and wait is not None:
                wait = RATE_LIMIT_WAIT_SECONDS
        if wait is not None:
            print(f"  {problem}. Trying again in {wait} seconds.", flush=True)
            sleep(wait)
    raise FetchError(f"{problem}. Gave up after {len(RETRY_WAITS_SECONDS) + 1} tries")


def _reason(reply):
    """Return Open-Meteo's explanation of an error, when there is one."""
    try:
        reason = reply.json().get("reason")
    except (ValueError, AttributeError):
        return ""
    return f" ({reason})" if reason else ""
