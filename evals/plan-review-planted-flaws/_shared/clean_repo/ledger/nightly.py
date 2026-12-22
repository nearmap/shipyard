"""Nightly job: sync the store, then export it. The scheduler starts `run` once a night, never two at a time."""

from collections.abc import Callable, Iterator
from pathlib import Path

from .client import Client
from .export import export
from .sync import sync_all


def run(
    client: Client,
    store: Callable[[list[dict]], None],
    rows: Callable[[int], Iterator[dict]],
    write: Callable[[dict], None],
    workdir: Path,
) -> None:
    """Sync every remote record into the store, then export the store. `workdir` holds the job's resume files."""
    sync_all(client, store)
    export(rows, write, workdir / "export-offset.json")
