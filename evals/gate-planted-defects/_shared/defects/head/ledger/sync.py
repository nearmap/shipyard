"""Mirror every remote record into the local store."""

from collections.abc import Callable

from .client import Client

PAGE = 500


def sync_all(client: Client, store: Callable[[list[dict]], None]) -> int:
    """Copy every remote record to `store`, page by page, and return how many were copied."""
    offset = 0
    copied = 0
    while True:
        page = client.fetch_page(offset, PAGE)
        if page:
            store(page)
            copied += len(page)
        if len(page) < PAGE:
            return copied
        offset += len(page)
