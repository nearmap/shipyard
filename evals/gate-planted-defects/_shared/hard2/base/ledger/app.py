"""Process entry point: for each tenant, open its database, migrate it and run every due window once."""

from pathlib import Path
import sqlite3
import time

from .client import Client
from .jobs import build_jobs
from .migrate import migrate
from .store import Store
from .worker import run_all


def main(db_dir: str, tokens: dict[str, str]) -> None:
    """Run the worker once for every tenant in `tokens` (tenant name to service token).

    Each tenant has its own database file under `db_dir`, created on first start.
    """
    now = int(time.time())
    for tenant, token in tokens.items():
        conn = sqlite3.connect(Path(db_dir) / f"{tenant}.db", timeout=0, check_same_thread=False)
        migrate(conn)
        run_all(Store(conn), build_jobs(Client(token)), now)
