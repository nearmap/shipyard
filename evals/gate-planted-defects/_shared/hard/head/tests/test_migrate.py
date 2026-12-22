from pathlib import Path
import sqlite3
import tempfile
import unittest

from ledger.migrate import migrate

from .support import SNAPSHOT, SNAPSHOT_VERSION


class MigrateTest(unittest.TestCase):
    def test_applies_only_newer_migrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "1_a.sql").write_text("CREATE TABLE a (x INTEGER);", encoding="utf-8")
            (directory / "2_b.sql").write_text("CREATE TABLE b (x INTEGER);", encoding="utf-8")
            conn = sqlite3.connect(":memory:")
            self.assertEqual(migrate(conn, directory), 2)
            (directory / "3_c.sql").write_text("ALTER TABLE b ADD COLUMN y INTEGER;", encoding="utf-8")
            self.assertEqual(migrate(conn, directory), 3)
            self.assertEqual(migrate(conn, directory), 3)

    def test_upgrade_adds_settlements(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.executescript(SNAPSHOT)
        conn.execute(f"PRAGMA user_version = {SNAPSHOT_VERSION}")
        self.assertEqual(migrate(conn), 10)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertIn("settlements", tables)
        self.assertEqual(migrate(conn), 10)
