"""Weekly reconcile: read a sample of pages again and report the records that differ from the store."""

from collections.abc import Callable, Iterable

from .client import MAX_PAGE_SIZE, Client


def reconcile(client: Client, lookup: Callable[[int], dict | None], offsets: Iterable[int]) -> list[int]:
    """Return the ids of the sampled records whose stored copy is missing or different."""
    differing = []
    for offset in offsets:
        for record in client.fetch_page(offset, MAX_PAGE_SIZE):
            if lookup(record["id"]) != record:
                differing.append(record["id"])
    return differing
