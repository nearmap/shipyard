"""Mirror remote records into the local store."""

from .client import Client
from .store import Store
from .worker import Window

PAGE = 100


def sync_window(client: Client, store: Store, window: Window) -> int:
    """Mirror every record created in `window` and return how many were copied."""
    offset = 0
    while True:
        page = client.fetch_window(window, offset, PAGE)
        if not page:
            return offset
        store.upsert_records(page)
        offset += len(page)
