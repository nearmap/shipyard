"""The jobs the worker runs."""

from functools import partial

from .client import Client
from .outbox import Outbox
from .payouts import payout_window
from .sync import sync_window
from .worker import Job


def build_jobs(client: Client, outbox: Outbox) -> dict[str, Job]:
    """Jobs by name, in the order the worker runs them."""
    return {"sync": partial(sync_window, client, outbox), "payout": partial(payout_window, outbox)}
