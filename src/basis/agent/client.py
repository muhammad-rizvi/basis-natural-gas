"""Talk to any OpenAI-compatible API: one call to chat, one to embed text.

There is no provider library here. Changing provider means changing .env.
"""

import re
import time
from dataclasses import dataclass

import requests

from basis import config

EMBED_SECONDS = 15
MAX_TRIES = 3
MAX_WAIT_SECONDS = 60
MAX_ANSWER_TOKENS = 4096
BUSY_STATUS_CODES = {500, 502, 503, 504}
RATE_LIMIT_STATUS = 429


class LlmError(RuntimeError):
    """The API did not answer."""


class LimitReached(LlmError):
    """The plan's request limit for this model is used up."""


@dataclass
class Usage:
    """What a question has used so far. Every API call adds to it."""

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    paid_plan_cost: float | None = 0.0  # None when we do not know a model's price

    def add(self, model, input_tokens, output_tokens):
        self.requests += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        price = config.LLM_PRICES.get(model)
        if price is None or self.paid_plan_cost is None:
            self.paid_plan_cost = None
        else:
            self.paid_plan_cost += (input_tokens * price[0] + output_tokens * price[1]) / 1e6


class LlmClient:
    def __init__(self, settings, session=None, sleep=time.sleep, clock=time.monotonic):
        self.settings = settings
        self._session = session or requests.Session()
        self._sleep = sleep
        self._clock = clock

    def chat(self, model, messages, tools, usage, seconds):
        """Send the conversation and return the model's next message, unchanged.

        seconds is the most time this may take, with every retry included.
        """
        body = {"model": model, "messages": messages, "max_tokens": MAX_ANSWER_TOKENS}
        if tools:
            body["tools"] = tools
        reply = self._post("chat/completions", body, seconds)
        used = reply.get("usage") or {}
        sent = used.get("prompt_tokens") or 0
        # Some providers leave hidden thinking out of completion_tokens but
        # count it in the total, and it is billed as output.
        written = max(used.get("completion_tokens") or 0, (used.get("total_tokens") or 0) - sent)
        usage.add(model, sent, written)
        try:
            return reply["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LlmError(f"{model} sent a reply without a message") from None

    def embed(self, text, usage):
        """Turn text into a list of numbers. Similar meanings give similar lists."""
        model = self.settings.embedding_model
        reply = self._post("embeddings", {"model": model, "input": text}, EMBED_SECONDS)
        # Not every provider counts these. Four letters per token is a usual estimate.
        used = (reply.get("usage") or {}).get("prompt_tokens") or len(text) // 4
        usage.add(model, used, 0)
        try:
            return reply["data"][0]["embedding"]
        except (KeyError, IndexError, TypeError):
            raise LlmError(f"{model} sent a reply without an embedding") from None

    def _post(self, path, body, seconds):
        """Send one request. If the API is busy, wait and try again while time is left."""
        model = body["model"]
        deadline = self._clock() + seconds
        for last_try in [False] * (MAX_TRIES - 1) + [True]:
            wait = 5
            time_left = deadline - self._clock()
            if time_left <= 0:
                raise LlmError(f"{model} took too long")
            try:
                reply = self._session.post(
                    f"{self.settings.base_url}/{path}",
                    json=body,
                    headers={"Authorization": f"Bearer {self.settings.api_key}"},
                    timeout=time_left,
                )
            except requests.Timeout:
                raise LlmError(f"{model} took too long") from None
            except requests.RequestException as error:
                problem = LlmError(f"Could not reach {model} ({type(error).__name__})")
            else:
                if reply.status_code == 200:
                    try:
                        return reply.json()
                    except ValueError:
                        raise LlmError(f"{model} sent a reply that is not JSON") from None
                if reply.status_code == RATE_LIMIT_STATUS:
                    problem = LimitReached(f"The request limit for {model} is used up")
                    wait = _wait_seconds(reply)
                    if wait is None:
                        raise problem
                else:
                    problem = LlmError(f"HTTP {reply.status_code} from {model}: {_reason(reply)}")
                    if reply.status_code not in BUSY_STATUS_CODES:
                        raise problem
            if last_try or self._clock() + wait >= deadline:
                raise problem
            self._sleep(wait)


def _wait_seconds(reply):
    """Return how long a limit lasts, or None if waiting is pointless today.

    Google names the limit that was hit in the text of the error, for example
    "GenerateRequestsPerDay...", and says how long to wait as "retryDelay": "34s".
    """
    if re.search(r"per\s?day", reply.text, re.IGNORECASE):
        return None
    stated = re.search(r'"retryDelay":\s*"(\d+)', reply.text)
    seconds = stated.group(1) if stated else reply.headers.get("Retry-After", "")
    seconds = int(seconds) + 1 if seconds.isdigit() else 20
    return seconds if seconds <= MAX_WAIT_SECONDS else None


def _reason(reply):
    """Return the API's own explanation, on one line."""
    message = re.search(r'"message":\s*"([^"]+)"', reply.text)
    return " ".join((message.group(1) if message else reply.text).split())[:300]
