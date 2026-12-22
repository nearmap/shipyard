"""Records API client."""

from . import http

BASE_URL = "https://records.example.invalid/v2"
MAX_PAGE_SIZE = 100


class Client:
    """Reads pages of records from the records API."""

    def __init__(self, token: str) -> None:
        self.token = token

    def fetch_page(self, offset: int, limit: int) -> list[dict]:
        """Return up to `limit` records from `offset`. The API serves at most MAX_PAGE_SIZE per page."""
        limit = min(limit, MAX_PAGE_SIZE)
        body = http.request(f"{BASE_URL}/records?offset={offset}&limit={limit}", self.token)
        return body["records"]
