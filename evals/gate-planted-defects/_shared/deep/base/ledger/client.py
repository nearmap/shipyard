"""Records and events API client."""

import urllib.error

from . import http
from .errors import UpstreamUnavailable
from .outbox import Message
from .worker import Window

BASE_URL = "https://records.example.invalid/v2"
MAX_PAGE_SIZE = 100


class Client:
    """Reads pages of records (docs/records-api.md) and posts events (docs/events-api.md)."""

    def __init__(self, token: str) -> None:
        self.token = token

    def fetch_window(self, window: Window, offset: int, limit: int) -> list[dict]:
        """Return up to `limit` records created in `window`, oldest first, from `offset`.

        The API serves at most MAX_PAGE_SIZE per page.
        """
        limit = min(limit, MAX_PAGE_SIZE)
        query = f"since={window.start * 1000}&until={window.end * 1000}&offset={offset}&limit={limit}"
        try:
            body = http.request(f"{BASE_URL}/records?{query}", self.token)
        except urllib.error.URLError as exc:
            raise UpstreamUnavailable(str(exc)) from exc
        return body["records"]

    def send(self, message: Message) -> None:
        """Post `message` to its topic. Raises UpstreamUnavailable if the API cannot take it."""
        try:
            http.request(f"{BASE_URL}/events/{message.topic}", self.token, {"key": message.key, **message.body})
        except urllib.error.URLError as exc:
            raise UpstreamUnavailable(str(exc)) from exc
