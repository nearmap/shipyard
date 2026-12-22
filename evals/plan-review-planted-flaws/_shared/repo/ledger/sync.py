"""Mirror every remote record into the local store."""

from collections.abc import Callable

from .client import MAX_PAGE_SIZE, Client


def sync_all(client: Client, store: Callable[[list[dict]], None]) -> int:
    """Copy every remote record to `store`, page by page from offset 0, and return how many were copied."""
    offset = 0
    while True:
        page = client.fetch_page(offset, MAX_PAGE_SIZE)
        if page:
            store(page)
            offset += len(page)
        if len(page) < MAX_PAGE_SIZE:
            return offset
