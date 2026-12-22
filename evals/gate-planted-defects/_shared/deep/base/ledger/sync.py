"""Mirror remote records into the local store."""

from .client import Client
from .outbox import Outbox
from .store import Store
from .worker import Window

PAGE = 100


def sync_window(client: Client, outbox: Outbox, store: Store, window: Window) -> int:
    """Mirror every record created in `window`, tell the dashboard, and return how many were copied."""
    offset = 0
    while True:
        page = client.fetch_window(window, offset, PAGE)
        if not page:
            outbox.enqueue("ledger.mirrored", f"mirrored:{window.start}", {"start": window.start, "records": offset})
            return offset
        store.upsert_records(page)
        offset += len(page)
