"""Regression tests for cross-database named-column row access.

No live PostgreSQL database is needed. Fake cursors reproduce the tuple rows
returned by psycopg's default row factory and the dict rows used by
psycopg.rows.dict_row, so queue_logic must handle both consistently.
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

import queue_logic as ql  # noqa: E402


class FakeCursor:
    def __init__(self, rows: list[object], description: object) -> None:
        self._rows = rows
        self.description = description

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
        return None

    def fetchall(self) -> list[object]:
        return list(self._rows)


class FakeConnection:
    autocommit = False

    def __init__(self, rows: list[object], description: object) -> None:
        self.rows = rows
        self.description = description

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.rows, self.description)


class RowAdapterTestCase(unittest.TestCase):
    def test_tuple_rows_use_cursor_description_for_named_access(self) -> None:
        description = [("max_ticket",), ("status",)]
        conn = ql._ConnectionAdapter(
            FakeConnection([(150, "waiting")], description),
            postgres=True,
        )
        row = conn.execute("SELECT ...").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["max_ticket"], 150)
        self.assertEqual(row["status"], "waiting")
        self.assertEqual(row[0], 150)
        self.assertEqual([r["max_ticket"] for r in conn.execute("SELECT ...").fetchall()], [150])

    def test_dict_rows_work_with_named_and_integer_access(self) -> None:
        description = [("value",), ("name",)]
        conn = ql._ConnectionAdapter(
            FakeConnection([{"value": "4.0", "name": "Alex"}], description),
            postgres=True,
        )
        row = conn.execute("SELECT ...").fetchone()
        self.assertEqual(row["value"], "4.0")
        self.assertEqual(row["name"], "Alex")
        self.assertEqual(row[0], "4.0")

    def test_sqlite_rows_keep_existing_behavior(self) -> None:
        raw = sqlite3.connect(":memory:")
        try:
            cursor = raw.execute("SELECT 5 AS c, 'waiting' AS status")
            result = ql._ResultAdapter(cursor.fetchall(), cursor.description)
            row = result.fetchone()
            self.assertEqual(row["c"], 5)
            self.assertEqual(row["status"], "waiting")
            self.assertEqual(row[0], 5)
        finally:
            raw.close()

    def test_tuple_without_description_gives_a_clear_error(self) -> None:
        row = ql._RowAdapter((150,))
        with self.assertRaisesRegex(TypeError, "named column 'max_ticket'"):
            _ = row["max_ticket"]


if __name__ == "__main__":
    unittest.main()
