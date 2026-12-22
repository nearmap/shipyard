"""Process entry point: open the database, migrate it and run every due window once."""

import sqlite3
import time

from .client import Client
from .jobs import build_jobs
from .migrate import migrate
from .store import Store
from .worker import run_all


def main(db_path: str, token: str) -> None:
    """Run the worker once against the database at `db_path`, creating it on first start."""
    conn = sqlite3.connect(db_path, timeout=0, check_same_thread=False)
    migrate(conn)
    run_all(Store(conn), build_jobs(Client(token)), int(time.time()))
