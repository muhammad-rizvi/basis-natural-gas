"""Stand-ins for the network, shared by the tests."""


class FakeReply:
    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


class ScriptedSession:
    """Gives out prepared replies in order. An exception in the list is raised."""

    def __init__(self, *replies):
        self._replies = list(replies)
        self.requests = []

    def get(self, url, params, timeout):
        self.requests.append(params)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
