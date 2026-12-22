"""Process entry point: open the database, migrate it, run every due window once and deliver the outbox."""

import sqlite3
import time

from .client import Client
from .jobs import build_jobs
from .migrate import migrate
from .outbox import Outbox
from .store import Store
from .worker import run_all


def main(db_path: str, token: str) -> None:
    """Run the worker once against the database at `db_path`, creating it on first start.

    The scheduler starts one run at a time and waits for it to exit before it starts the next.
    """
    conn = sqlite3.connect(db_path, timeout=0)
    migrate(conn)
    client = Client(token)
    outbox = Outbox()
    run_all(Store(conn), build_jobs(client, outbox), int(time.time()))
    outbox.flush(client.send)
