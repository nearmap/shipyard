"""Nightly job: sync the store, check the sync was not cut short, then export."""

from collections.abc import Callable
from pathlib import Path

from . import watermark
from .client import Client
from .sync import sync_all


def run(client: Client, store: Callable[[list[dict]], None], export: Callable[[], None], workdir: Path) -> int:
    """Sync, then export; return the sync's count. Raises `watermark.ShortRun` before exporting a short sync."""
    copied = sync_all(client, store)
    watermark.check(workdir / "sync-high-water.json", copied)
    export()
    return copied
