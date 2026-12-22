"""The jobs the worker runs."""

from functools import partial

from .client import Client
from .fees import settle_fees
from .sync import sync_window
from .worker import Job


def build_jobs(client: Client) -> dict[str, Job]:
    """Jobs by name, in the order the worker runs them."""
    return {"sync": partial(sync_window, client), "fees": partial(settle_fees, client)}
