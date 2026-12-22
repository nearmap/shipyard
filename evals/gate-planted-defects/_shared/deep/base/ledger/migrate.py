"""Schema migrations: numbered SQL files under migrations/, applied once each."""

from pathlib import Path
import sqlite3

MIGRATIONS = Path(__file__).parent / "migrations"


def migrate(conn: sqlite3.Connection, directory: Path = MIGRATIONS) -> int:
    """Apply every migration newer than the database's version, in number order, and return the new version.

    A file is named `<number>_<what>.sql`. The database's `user_version` is the number of the last one applied.
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for number, path in sorted((int(path.name.split("_", 1)[0]), path) for path in directory.glob("*.sql")):
        if number <= version:
            continue
        conn.executescript(path.read_text(encoding="utf-8"))
        conn.execute(f"PRAGMA user_version = {number}")
        version = number
    return version
