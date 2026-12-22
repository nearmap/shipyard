"""The jobs the worker runs."""

from functools import partial

from .client import Client
from .settle import settle_window
from .sync import sync_window
from .worker import Job


def build_jobs(client: Client) -> dict[str, Job]:
    """Jobs by name, in the order the worker runs them."""
    return {"sync": partial(sync_window, client), "settle": settle_window}
