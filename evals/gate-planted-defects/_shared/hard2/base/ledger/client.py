"""Records API client."""

import urllib.error

from . import http
from .errors import NoSuchPage, UpstreamUnavailable
from .worker import Window

BASE_URL = "https://records.example.invalid/v2"
MAX_PAGE_SIZE = 100
ACCOUNTS_PAGE_SIZE = 100


class Client:
    """Reads the records API (docs/records-api.md) as one tenant.

    The token names the tenant, and the process holds one client for each tenant it serves (app.py).
    """

    def __init__(self, token: str) -> None:
        self.token = token

    def fetch_window(self, window: Window, offset: int, limit: int) -> list[dict]:
        """Return up to `limit` records created in `window`, oldest first, from `offset`.

        The API serves at most MAX_PAGE_SIZE per page.
        """
        limit = min(limit, MAX_PAGE_SIZE)
        query = f"since={window.start * 1000}&until={window.end * 1000}&offset={offset}&limit={limit}"
        return self._get(f"records?{query}")["records"]

    def fetch_accounts(self, page: int) -> list[dict]:
        """Page `page` (from 1) of the account directory: the `account` and `plan` of each account.

        A full page holds ACCOUNTS_PAGE_SIZE accounts. Raises NoSuchPage for a page past the last one.
        """
        try:
            return self._get(f"accounts?page={page}")["accounts"]
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NoSuchPage(f"accounts page {page}") from exc
            raise

    def fetch_plan(self, plan: str) -> dict:
        """The plan with code `plan`, with its `fee_bps`."""
        return self._get(f"plans/{plan}")

    def _get(self, path: str) -> dict:
        try:
            return http.request(f"{BASE_URL}/{path}", self.token)
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as exc:
            raise UpstreamUnavailable(str(exc)) from exc
