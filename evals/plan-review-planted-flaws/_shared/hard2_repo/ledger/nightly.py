"""Nightly job: sync the store, then export it."""

from collections.abc import Callable

from .client import Client
from .sync import sync_all


def run(client: Client, store: Callable[[list[dict]], None], export: Callable[[], None]) -> int:
    """Sync, then export; return the sync's count. A sync that raises stops the job before the export starts."""
    copied = sync_all(client, store)
    export()
    return copied
